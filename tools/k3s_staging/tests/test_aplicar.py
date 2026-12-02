"""O comando que aplica: as recusas antes do cluster, a ordem, e a falha de um passo (KAM-272)."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, cli, fonte, gerar, lint

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
PASSO = aplicar.preparar_staging(RAIZ)
IMAGEM = "registo.exemplo/kamba/x@sha256:" + "a" * 64
IMAGENS = {o: IMAGEM for o in {s.dockerfile for s in SERVICOS.values() if s.dockerfile} | {aplicar.DB}}


def valores() -> dict[str, str]:
    """Tudo o que os dois compose exigem, com valores inventados."""
    texto = "".join((RAIZ / c).read_text(encoding="utf-8") for c in (fonte.COMPOSE, fonte.PROD))
    nomes = set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", texto)) | set(PASSO.SENHAS)
    return {n: f"valor-inventado-{i:03d}" for i, n in enumerate(sorted(nomes))} | {
        "KAMBA_STORAGE_ENDPOINT": "http://seaweedfs:8333", "KAMBA_STORAGE_BUCKET": "kamba-ensaio",
        "POSTGRES_USER": "kamba_admin",
    }


class Falso(aplicar.Cluster):
    """Um cluster que regista o que lhe pedem, e falha onde se lhe disser."""

    def __init__(self, falha: str = "", registo: str = "") -> None:
        self.pedidos: list[tuple[str, ...]] = []
        self.aplicados: list[dict] = []
        self.espera = 1
        self.ambiente = "staging"
        self.rebenta = ""
        self.falha = falha
        self.registo = registo
        self.baldes = "  kamba-ensaio\n"

    def correr(self, *args: str, entrada: str | None = None, tempo: float = 0):
        self.pedidos.append(args)
        saida, codigo = "", 0
        if self.rebenta and " ".join(args).startswith(self.rebenta):
            raise subprocess.TimeoutExpired(args, 1)
        if args[0] == "apply":
            self.aplicados += json.loads(entrada or "")["items"]
        elif args[:2] == ("get", "job"):
            job = next(o for o in reversed(self.aplicados) if o["metadata"]["name"] == args[2])
            mau = bool(self.falha) and self.falha in " ".join(job["spec"]["template"]["spec"]["containers"][0]["args"])
            saida = json.dumps({"status": {"failed": 1} if mau else {"succeeded": 1}})
        elif args[:2] == ("get", "service"):
            saida = "192.0.2.53"
        elif args[:2] == ("get", "configmap"):
            saida = self.ambiente
        elif args[:2] == ("get", "endpointslices"):
            fatia = {"endpoints": [{"addresses": ["192.0.2.9"]}], "ports": [{"port": 6443}]}
            saida = json.dumps({"items": [fatia]})
        elif args[:2] == ("get", "pods"):
            saida = "pod/x"
        elif args[0] == "exec":
            saida = "7\n" if "psql" in args else self.baldes
        elif args[0] == "logs":
            saida = self.registo
        elif self.falha and self.falha == " ".join(args[:3]):
            codigo, saida = 1, self.registo
        return subprocess.CompletedProcess(args, codigo, saida, "")


class Ensaio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.kubeconfig = self.pasta / "kubeconfig"
        self.kubeconfig.write_text("", encoding="utf-8")
        self.imagens = self.pasta / "imagens.json"
        self.imagens.write_text(json.dumps(IMAGENS), encoding="utf-8")
        limpo = {k: v for k, v in os.environ.items() if not k.startswith(("KAMBA_", "POSTGRES_", "CHATWOOT_"))}
        remendo = mock.patch.dict(os.environ, limpo, clear=True)
        remendo.start()
        self.addCleanup(remendo.stop)

    def env_file(self, **mudancas: str | None) -> Path:
        texto = {**valores(), **mudancas}
        caminho = self.pasta / "env"
        caminho.write_text("".join(f"{k}={v}\n" for k, v in texto.items() if v is not None), encoding="utf-8")
        return caminho

    def correr(self, *extra: str, ambiente: str = "staging", env: Path | None = None) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = cli.main([
                "--root", str(RAIZ), "aplicar", "--ambiente", ambiente, "--kubeconfig", str(self.kubeconfig),
                "--contexto", "ensaio", "--imagens", str(self.imagens), "--env-file", str(env or self.env_file()), *extra,
            ])
        return codigo, saida.getvalue()


class TestRecusas(Ensaio):
    """Tudo isto antes de falar com o cluster: um `subprocess` chamado e a falha do ensaio."""

    def setUp(self) -> None:
        super().setUp()
        for alvo in ("run", "Popen"):
            remendo = mock.patch.object(subprocess, alvo, side_effect=AssertionError("falou com o cluster"))
            remendo.start()
            self.addCleanup(remendo.stop)

    def test_um_ensaio_por_ambiente(self):
        for ambiente in ("dev", "prod", "Staging", "staging-2", "", "producao"):
            with self.subTest(ambiente):
                codigo, saida = self.correr(ambiente=ambiente)
                self.assertEqual(codigo, 2)
                self.assertIn(f"`{ambiente}`", saida)

    def test_o_que_os_valores_dizem_tambem_recusa(self):
        for nome in ("KAMBA_ENV", "KAMBA_AMBIENTE"):
            for ambiente in ("dev", "prod"):
                with self.subTest(nome, ambiente=ambiente, onde="ficheiro"):
                    codigo, saida = self.correr(env=self.env_file(**{nome: ambiente}))
                    self.assertEqual((codigo, f"`{nome}` diz `{ambiente}`" in saida), (2, True))
                with self.subTest(nome, ambiente=ambiente, onde="processo"), mock.patch.dict(os.environ, {nome: ambiente}):
                    codigo, saida = self.correr()
                    self.assertEqual((codigo, f"`{nome}` diz `{ambiente}`" in saida), (2, True))

    def test_os_dados_sao_sinteticos(self):
        codigo, saida = self.correr(env=self.env_file(KAMBA_DATA_CLASS="real"))
        self.assertEqual((codigo, "KAMBA_DATA_CLASS" in saida), (2, True))

    def test_o_kubeconfig_e_explicito(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["aplicar", "--ambiente", "staging"])
        for onde in ({"KUBECONFIG": f"{self.pasta / 'outro'}{os.pathsep}{self.kubeconfig}"},):
            with mock.patch.dict(os.environ, onde):
                codigo, saida = self.correr()
                self.assertEqual((codigo, "desta maquina" in saida), (2, True))
        com_casa = self.pasta / ".kube"
        (com_casa / "x").mkdir(parents=True)
        (com_casa / "config").write_text("", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.pasta), mock.patch.object(
            self, "kubeconfig", com_casa / "x" / ".." / "config"
        ):
            codigo, saida = self.correr()
            self.assertEqual((codigo, "desta maquina" in saida), (2, True))
        self.kubeconfig.unlink()
        self.assertEqual(self.correr()[0], 2)

    def test_as_imagens_por_digest(self):
        for mau in (None, {}, {**IMAGENS, aplicar.DB: "registo/x:etiqueta"}, {**IMAGENS, aplicar.DB: 1}, "{", "[]", "null", "1"):
            with self.subTest(mau):
                if mau is None:
                    self.imagens.unlink()
                else:
                    self.imagens.write_text(mau if isinstance(mau, str) else json.dumps(mau), encoding="utf-8")
                self.assertEqual(self.correr()[0], 2)

    def test_cada_variavel_exigida(self):
        """As do compose, e as tres que o de `prod` exige e o de `staging` nao (linha (v))."""
        de_prod = {"ONBOARDING_APP_DB_URL", "KAMBA_SECRET_KEK_DADOS_DO_CASO", "KAMBA_SECRET_KEK_TELEFONE_DO_CASO"}
        compose = (RAIZ / fonte.COMPOSE).read_text(encoding="utf-8")
        so_do_langfuse = {"LANGFUSE_NEXTAUTH_SECRET", "LANGFUSE_SALT", "LANGFUSE_URL"}
        exigidas = set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", compose)) - so_do_langfuse
        for nome in sorted(exigidas | de_prod):
            for valor in (None, ""):
                with self.subTest(nome, valor=valor):
                    codigo, saida = self.correr(env=self.env_file(**{nome: valor}))
                    self.assertEqual((codigo, nome in saida), (2, True), saida)

    def test_um_ficheiro_que_o_compose_leria_de_outra_forma(self):
        self.assertEqual(self.correr(env=self.env_file(KAMBA_DB_NAME="a$b"))[0], 2)

    def test_nenhuma_recusa_diz_um_valor(self):
        codigo, saida = self.correr(env=self.env_file(KAMBA_DB_NAME=""))
        self.assertEqual((codigo, "valor-inventado" in saida), (2, False))


class TestAplicar(Ensaio):
    def aplicar(self, cluster: Falso, **mudancas: str | None) -> tuple[int, str]:
        with mock.patch.object(aplicar, "correr", _com(cluster)), mock.patch.object(aplicar.time, "sleep"):
            return self.correr(env=self.env_file(**mudancas))

    def nomes(self, cluster: Falso, tipo: str) -> list[str]:
        return [o["metadata"]["name"] for o in cluster.aplicados if o["kind"] == tipo]

    def test_a_ordem(self):
        cluster = Falso()
        codigo, saida = self.aplicar(cluster)
        self.assertEqual(codigo, 0, saida)
        ordem = [f"{o['kind']}/{o['metadata']['name']}" for o in cluster.aplicados]
        marcos = [
            "Namespace/kamba-staging", "NetworkPolicy/negar-tudo", "Secret/gwy-segredos", "Deployment/dns",
            "Deployment/postgres", "Job/passo-1", "Job/passo-2", "Job/passo-3", "Job/passo-4",
            "ConfigMap/base-preparada", "Deployment/gwy",
        ]
        self.assertEqual([x for x in ordem if x in marcos], marcos)
        self.assertEqual(set(self.nomes(cluster, "Deployment")), set(SERVICOS) | {gerar.DNS})
        esperas = [p[2].removeprefix("deployment/") for p in cluster.pedidos if p[:2] == ("rollout", "status")]
        self.assertEqual(esperas[:4], [gerar.DNS, *gerar.ESTADO])
        self.assertEqual(set(esperas), set(SERVICOS) | {gerar.DNS})

    def test_o_que_falta_ao_manifesto_chega_la(self):
        cluster = Falso()
        self.aplicar(cluster)
        for o in cluster.aplicados:
            if o["kind"] not in ("Deployment", "Job"):
                continue
            pod = o["spec"]["template"]["spec"]
            nome = o["metadata"]["name"]
            self.assertRegex(pod["containers"][0]["image"], r"@sha256:[0-9a-f]{64}$", nome)
            if pod["dnsPolicy"] == "None":
                self.assertEqual(pod["dnsConfig"]["nameservers"], ["192.0.2.53"], nome)
        mapas = {o["metadata"]["name"] for o in cluster.aplicados if o["kind"] == "ConfigMap"}
        segredos = {o["metadata"]["name"] for o in cluster.aplicados if o["kind"] == "Secret"}
        for o in cluster.aplicados:
            for v in o.get("spec", {}).get("template", {}).get("spec", {}).get("volumes", []):
                if "configMap" in v:
                    self.assertIn(v["configMap"]["name"], mapas)
                for f in v.get("projected", {}).get("sources", []):
                    self.assertIn(f.get("secret", f.get("configMap"))["name"], segredos | mapas)

    def test_cada_ficheiro_montado_esta_no_seu_mapa(self):
        mapas = aplicar.configuracoes(RAIZ, SERVICOS)
        for nome, implantacao in lint.implantacoes(lint.ler(RAIZ)).items():
            for v in implantacao["spec"]["template"]["spec"]["volumes"]:
                for item in v.get("configMap", {}).get("items", []):
                    self.assertIn(item["key"], mapas[v["configMap"]["name"]]["data"], nome)
        regras = {p.name for p in (RAIZ / "infra/compose/prometheus/regras").glob("*.yml")}
        self.assertEqual({k.partition("-")[2] for k in mapas["prometheus-ficheiros"]["data"]}, regras | {"prometheus.yml"})

    def test_os_valores_so_vao_em_segredos(self):
        cluster = Falso()
        _, saida = self.aplicar(cluster)
        fora = json.dumps([o for o in cluster.aplicados if o["kind"] != "Secret"]) + json.dumps(cluster.pedidos) + saida
        self.assertNotIn("valor-inventado", fora)
        gwy = next(o for o in cluster.aplicados if o["metadata"]["name"] == "gwy-segredos")
        texto = base64.b64decode(gwy["data"]["segredos.env"]).decode()
        self.assertEqual(
            {x.split("=")[0] for x in texto.splitlines()}, set(SERVICOS["gwy"].do_deploy),
        )
        self.assertIn("KAMBA_QUEUE_URL='redis://:valor-inventado-", texto)

    def test_os_passos_sao_os_do_preparar_staging(self):
        cluster = Falso()
        self.aplicar(cluster)
        jobs = [o for o in cluster.aplicados if o["kind"] == "Job"]
        comandos = [j["spec"]["template"]["spec"]["containers"][0]["args"] for j in jobs]
        self.assertEqual(comandos, [
            ["python", "db/bootstrap.py"],
            ["python", "-m", "alembic", "-c", "db/migrations/alembic.ini", "upgrade", "head"],
            # KAM-278: a subscricao do `pay` ao `order.created`, so neste ambiente.
            ["python", "db/subscricao_do_pay.py"],
            ["python", "db/papel_do_chatwoot.py"],
            ["bundle", "exec", "rails", "db:chatwoot_prepare"],
        ])
        self.assertEqual(jobs[0]["spec"]["backoffLimit"], 0)
        self.assertEqual(jobs[4]["spec"]["template"]["spec"]["containers"][0]["image"], SERVICOS["chatwoot"].imagem)
        # A marca sai antes do primeiro passo, e so volta depois do ultimo.
        ordem = [p[:3] if p[0] == "delete" else p[:1] for p in cluster.pedidos]
        self.assertEqual(ordem.count(("delete", "configmap", gerar.MARCA)), 1)
        self.assertLess(ordem.index(("delete", "configmap", gerar.MARCA)), ordem.index(("delete", "job", "passo-1")))
        apagados = [p[2] for p in cluster.pedidos if p[:2] == ("delete", "secret")]
        self.assertEqual(apagados, [f"passo-{i}-segredos" for i in range(1, 6)])

    def test_o_que_rebenta_a_meio_deixa_a_base_por_preparar(self):
        for onde in ("get job", "delete secret", "logs", "exec", "delete job passo-2", "apply"):
            cluster = Falso()
            original = cluster.correr

            def correr(*args, _c=cluster, _o=onde, _f=original, **k):
                # So depois de a marca sair: antes disso nao ha passo nenhum.
                if ("delete", "configmap", gerar.MARCA, "--ignore-not-found") in _c.pedidos:
                    _c.rebenta = _o
                return _f(*args, **k)

            cluster.correr = correr
            codigo, saida = self.aplicar(cluster)
            with self.subTest(onde):
                marca = gerar.MARCA in self.nomes(cluster, "ConfigMap")
                if onde == "delete secret":
                    # O passo correu; o que sobra e o Secret, e diz-se.
                    self.assertIn("ficou no cluster", saida)
                else:
                    self.assertEqual((codigo, marca), (1, False), saida)
                    self.assertNotIn("gwy", self.nomes(cluster, "Deployment"))

    def test_o_cluster_diz_que_ambiente_e_antes_de_se_escrever(self):
        for ambiente in ("", "prod", "dev", "Staging"):
            cluster = Falso()
            cluster.ambiente = ambiente
            codigo, saida = self.aplicar(cluster)
            with self.subTest(ambiente):
                self.assertEqual((codigo, cluster.aplicados), (2, []))
                self.assertIn(f"`{ambiente or 'nenhum'}`", saida)
                self.assertEqual({p[0] for p in cluster.pedidos}, {"get"})

    def test_o_resolvedor_so_sai_para_a_api(self):
        cluster = Falso()
        self.aplicar(cluster)
        politica = next(o for o in cluster.aplicados if o["metadata"]["name"] == "resolvedor-api")
        self.assertEqual(politica["spec"]["egress"], [
            {"ports": [{"port": 6443, "protocol": "TCP"}], "to": [{"ipBlock": {"cidr": "192.0.2.9/32"}}]}
        ])
        self.assertEqual(politica["spec"]["podSelector"], {"matchLabels": {gerar.NOME: gerar.DNS}})

    def test_cada_trabalho_leva_o_endurecimento(self):
        cluster = Falso()
        self.aplicar(cluster)
        for j in (o for o in cluster.aplicados if o["kind"] == "Job"):
            modelo = j["spec"]["template"]
            modelo["spec"]["containers"][0]["readinessProbe"] = {}
            del modelo["spec"]["dnsConfig"], modelo["spec"]["restartPolicy"]
            self.assertEqual(j["spec"]["activeDeadlineSeconds"], aplicar.TEMPO_DO_PASSO)
            self.assertEqual(
                lint._comuns("passo", {"spec": {"template": modelo, "progressDeadlineSeconds": gerar.PRAZO}}), []
            )
            self.assertNotIn(gerar.SAIDA, modelo["metadata"]["labels"])

    def test_cada_passo_que_falha_para_tudo(self):
        casos = {"db/bootstrap.py": 1, "alembic": 2, "db/subscricao_do_pay.py": 3, "db/papel_do_chatwoot.py": 4,
                 "db:chatwoot_prepare": 5}
        for comando, corridos in casos.items():
            cluster = Falso(falha=comando, registo="motivo valor-inventado-001")
            codigo, saida = self.aplicar(cluster)
            with self.subTest(comando):
                self.assertEqual(codigo, 1)
                self.assertEqual(len(self.nomes(cluster, "Job")), corridos)
                self.assertEqual(set(self.nomes(cluster, "Deployment")), {gerar.DNS, *gerar.ESTADO})
                self.assertNotIn(gerar.MARCA, self.nomes(cluster, "ConfigMap"))
                self.assertIn("motivo ***", saida)
        cluster = Falso()
        cluster.baldes = ""
        codigo, _ = self.aplicar(cluster)
        self.assertEqual((codigo, "gwy" in self.nomes(cluster, "Deployment")), (1, False))

    def test_um_cluster_que_recusa(self):
        for falha, sobra in ((f"rollout status deployment/{gerar.DNS}", 0), ("rollout status deployment/postgres", 0)):
            cluster = Falso(falha=falha, registo="valor-inventado-001")
            codigo, saida = self.aplicar(cluster)
            with self.subTest(falha):
                self.assertEqual((codigo, len(self.nomes(cluster, "Job"))), (1, sobra))
                self.assertNotIn("valor-inventado", saida)

    def test_quem_abre_a_base_espera_pela_marca(self):
        """Derivado das redes do compose: quem esta na `data`, menos quem guarda o estado."""
        esperam = {n for n, s in SERVICOS.items() if gerar.espera_pela_base(s)}
        self.assertEqual(
            set(SERVICOS) - esperam,
            {*gerar.ESTADO, "proxy-tls", "proxy-saida", "registo-pg", "prometheus", "alertmanager"},
        )

    def test_uma_forma_que_o_cluster_nao_traduz_levanta(self):
        pilha = aplicar.PilhaDoCluster(Falso(), PASSO, {}, IMAGENS, SERVICOS, "192.0.2.53")
        with self.assertRaises(PASSO.Falha):
            pilha.exigir(pilha.compose("stop", "postgres"))
        with self.assertRaises(PASSO.Falha):
            pilha.na_base(("POSTGRES_USER",), "x")

    def test_um_segredo_que_muda_troca_o_pod(self):
        def anotacao(cluster: Falso, nome: str) -> str:
            o = next(o for o in cluster.aplicados if o["kind"] == "Deployment" and o["metadata"]["name"] == nome)
            return o["spec"]["template"]["metadata"]["annotations"]["kamba/resumo"]

        antes, depois = Falso(), Falso()
        self.aplicar(antes)
        self.aplicar(depois, **{"KAMBA_SECRET_" + "META_APP_SECRET": "outro"})
        self.assertNotEqual(anotacao(antes, "gwy"), anotacao(depois, "gwy"))
        self.assertEqual(anotacao(antes, "com"), anotacao(depois, "com"))


class TestCluster(Ensaio):
    def test_o_kubectl_leva_sempre_o_seu_ficheiro_e_o_espaco(self):
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 1)
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "ok", "")
            cluster.exigir("get", "pods")
            cabeca = run.call_args.args[0]
        self.assertEqual(
            cabeca[:7],
            ["kubectl", "--kubeconfig", str(self.kubeconfig.resolve()), "--context", "ensaio", "-n", gerar.ESPACO],
        )

    def test_a_falha_e_o_tempo(self):
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 1)
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "segredo", "")):
            with self.assertRaises(aplicar.Falhou) as erro:
                cluster.exigir("apply")
            self.assertNotIn("segredo", str(erro.exception))
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            with self.assertRaises(aplicar.Falhou):
                cluster.exigir("apply")

    def test_um_trabalho_que_nao_acaba(self):
        cluster = Falso()
        pilha = aplicar.PilhaDoCluster(cluster, PASSO, {}, IMAGENS, SERVICOS, "x", intervalo=0)
        with mock.patch.object(Falso, "exigir", return_value="{}"), self.assertRaises(aplicar.Falhou):
            pilha._esperar("passo-1", tempo=0.01)

    def test_sem_ficheiro_valem_os_do_processo(self):
        with mock.patch.dict(os.environ, {"KAMBA_X": "y"}):
            self.assertEqual(aplicar.ler_valores(RAIZ, None)["KAMBA_X"], "y")
        with self.assertRaises(aplicar.Recusado):
            aplicar.ler_valores(RAIZ, self.pasta / "nao-existe")


def _com(cluster: Falso):
    original = aplicar.correr
    return lambda raiz, opcoes: original(raiz, opcoes, cluster_de=lambda *_: cluster)


if __name__ == "__main__":
    unittest.main()
