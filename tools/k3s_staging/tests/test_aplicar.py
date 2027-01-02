"""O comando que aplica: as recusas antes do cluster, a ordem, e a falha de um passo (KAM-272, KAM-294)."""

from __future__ import annotations

import argparse
import contextlib
import io
import itertools
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compose_prod import envoy
from k3s_staging import aplicar, cli, fonte, gerar, lint, valores
from k3s_staging.ambiente import STAGING

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
PASSO = aplicar.preparar_staging(RAIZ)
IMAGEM = "registo.exemplo/kamba/x@sha256:" + "a" * 64
#: A da base e outra, para que a espera na imagem de um servico se veja (KAM-321).
IMAGENS = {o: IMAGEM for o in {s.dockerfile for s in SERVICOS.values() if s.dockerfile}} | {
    aplicar.DB: "registo.exemplo/kamba/db@sha256:" + "b" * 64
}

#: O G2 (KAM-351) corre em cada `aplicar` que acaba em 0, e lancaria o guiao com o `kubectl` a serio. Os
#: ensaios dele sao o `test_jornada` e o `test_o_staging_do_puxar_corre_o_g2`; aqui fica de fora.
_SEM_G2 = mock.patch.object(aplicar, "g2", return_value=0)


def setUpModule() -> None:
    _SEM_G2.start()


def tearDownModule() -> None:
    _SEM_G2.stop()



CLASSIFICACAO = valores.Classificacao(RAIZ, SERVICOS, valores.Configuracao(RAIZ))
#: Um valor que, se aparecesse fora do no, o ensaio apanhava.
VALOR = "s3gr3d0" + "x" * 20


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
        self.baldes = "  kamba-staging\n"
        #: As chaves que o Secret dos valores tem no cluster: os nomes, e nunca um valor.
        self.chaves = sorted(CLASSIFICACAO.base)
        self.versoes = {"versao": "1"}
        #: O nome publico no Service `entrada` (KAM-581), e o do `Ingress` de antes (KAM-522).
        self.entrada = ""
        self.entrada_antiga = ""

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
        elif args == aplicar.LER_O_NOME:
            saida = self.entrada
        elif args == aplicar.LER_O_NOME_ANTIGO:
            saida = self.entrada_antiga
        elif args[:2] == ("get", "service"):
            saida = "192.0.2.53"
        elif args[:3] == ("get", "configmap", valores.NOMES):
            saida = json.dumps({"data": {"nomes": " ".join(self.chaves), **self.versoes}})
        elif args[:2] == ("get", "configmap"):
            saida = self.ambiente
        elif args[:2] == ("get", "secret"):
            raise AssertionError("o comando leu o Secret dos valores")
        elif args[:3] == ("get", "endpointslice", "kubernetes"):
            # Pelo nome, um objecto so (KAM-328): o RBAC por `resourceNames` nao serve um `list`.
            saida = json.dumps({"endpoints": [{"addresses": ["192.0.2.9"]}], "ports": [{"port": 6443}]})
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
        # A guarda da principal (KAM-350) le o git desta arvore, que e um ramo por fundir: ensaia-se a parte.
        principal = mock.patch.object(aplicar, "exigir_na_principal")
        self.na_principal = principal.start()
        self.addCleanup(principal.stop)

    def configuracao(self, **mudancas: str) -> Path:
        texto = (RAIZ / valores.CONFIGURACAO).read_text(encoding="utf-8")
        for nome, valor in mudancas.items():
            texto = __import__("re").sub(rf"(?m)^  {nome}: .*$", f"  {nome}: {valor}", texto)
        caminho = self.pasta / "configuracao.yaml"
        caminho.write_text(texto, encoding="utf-8")
        return caminho

    def correr(self, *extra: str, ambiente: str = "staging") -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = cli.main([
                "--root", str(RAIZ), "aplicar", "--ambiente", ambiente, "--kubeconfig", str(self.kubeconfig),
                "--contexto", "ensaio", "--imagens", str(self.imagens), *extra,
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

    def test_o_que_o_processo_diz_tambem_recusa(self):
        for nome in ("KAMBA_ENV", "KAMBA_AMBIENTE"):
            for ambiente in ("dev", "prod"):
                with self.subTest(nome, ambiente=ambiente), mock.patch.dict(os.environ, {nome: ambiente}):
                    codigo, saida = self.correr()
                    self.assertEqual((codigo, f"`{nome}` diz `{ambiente}`" in saida), (2, True))

    def test_os_dados_sao_sinteticos(self):
        codigo, saida = self.correr("--configuracao", str(self.configuracao(KAMBA_DATA_CLASS="real")))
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

    def test_uma_configuracao_com_outra_forma(self):
        for mau in (self.configuracao(KAMBA_STORAGE_DESTINO_COUNTRY="outra"), self.pasta / "nao-existe.yaml"):
            with self.subTest(mau.name):
                self.assertEqual(self.correr("--configuracao", str(mau))[0], 2)
        caminho = self.configuracao()
        caminho.write_text(caminho.read_text(encoding="utf-8") + "do_no:\n  X: y\n", encoding="utf-8")
        self.assertEqual(self.correr("--configuracao", str(caminho))[0], 2)


class TestAplicar(Ensaio):
    def aplicar(self, cluster: Falso, *extra: str) -> tuple[int, str]:
        with mock.patch.object(aplicar, "correr", _com(cluster)), mock.patch.object(aplicar.time, "sleep"):
            return self.correr(*extra)

    def nomes(self, cluster: Falso, tipo: str) -> list[str]:
        return [o["metadata"]["name"] for o in cluster.aplicados if o["kind"] == tipo]

    def test_o_correr_diz_a_causa_do_kubectl(self):
        """KAM-423: a ultima linha da saida, redigida, no erro que o `puxar` regista."""
        cluster = Falso(falha="delete configmap base-preparada",
                        registo='x\nThe Deployment "agr" is invalid: abc123def456ghi789jkl0 1 handler type')
        codigo, saida = self.aplicar(cluster)
        self.assertEqual(codigo, 1)
        self.assertIn('kubectl delete saiu com 1 (The Deployment "agr" is invalid: *** 1 handler type)', saida)

    def test_a_ordem(self):
        cluster = Falso()
        codigo, saida = self.aplicar(cluster)
        self.assertEqual(codigo, 0, saida)
        ordem = [f"{o['kind']}/{o['metadata']['name']}" for o in cluster.aplicados]
        marcos = [
            "Namespace/kamba-staging", "NetworkPolicy/negar-tudo", "ConfigMap/lancador", "Deployment/dns",
            "Deployment/postgres", "Job/passo-1", "Job/passo-2", "Job/passo-3", "Job/passo-4",
            "ConfigMap/base-preparada", "Deployment/gwy",
        ]
        self.assertEqual([x for x in ordem if x in marcos], marcos)
        self.assertEqual(set(self.nomes(cluster, "Deployment")), set(SERVICOS) | {gerar.DNS})
        esperas = [p[2].removeprefix("deployment/") for p in cluster.pedidos if p[:2] == ("rollout", "status")]
        self.assertEqual(esperas[:4], [gerar.DNS, *gerar.ESTADO])
        self.assertEqual(set(esperas), set(SERVICOS) | {gerar.DNS})

    def test_a_guarda_da_principal_corre_antes_do_cluster(self):
        """KAM-350: fora do ensaio, a guarda corre, e uma recusa dela nao fala com o cluster."""
        self.na_principal.side_effect = aplicar.Recusado("por fundir")
        cluster = Falso()
        codigo, saida = self.aplicar(cluster)
        self.assertEqual((codigo, cluster.pedidos), (2, []), saida)
        self.assertIn("por fundir", saida)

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
            nome = o["metadata"]["name"]
            for v in o.get("spec", {}).get("template", {}).get("spec", {}).get("volumes", []):
                if "configMap" in v and v["configMap"]["name"] == gerar.PESSOAS_DA_GESTAO:
                    # KAM-653: a lista de quem entra na pagina dos gestores e do servidor, e a instalacao nao lhe mexe.
                    self.assertEqual((nome in gerar.DA_GESTAO, v["configMap"]["optional"], v["configMap"]["name"] in mapas), (True, True, False))
                elif "configMap" in v:
                    self.assertIn(v["configMap"]["name"], mapas)
                for f in v.get("projected", {}).get("sources", []):
                    # O Secret dos valores escreve-o o `segredos`; o das trocas so existe a meio de uma (KAM-577).
                    origem = f.get("secret", f.get("configMap"))
                    if origem["name"] == STAGING.segredo_das_trocas:
                        self.assertIs(origem.get("optional"), True, nome)
                        continue
                    self.assertIn(origem["name"], segredos | mapas | {valores.SEGREDO})

    def test_cada_ficheiro_montado_esta_no_seu_mapa(self):
        mapas = aplicar.configuracoes(RAIZ, SERVICOS)
        for nome, implantacao in lint.implantacoes(lint.ler(RAIZ)).items():
            for v in implantacao["spec"]["template"]["spec"]["volumes"]:
                for item in v.get("configMap", {}).get("items", []):
                    self.assertIn(item["key"], mapas[v["configMap"]["name"]]["data"], nome)
        regras = {p.name for p in (RAIZ / "infra/compose/prometheus/regras").glob("*.yml")}
        self.assertEqual({k.partition("-")[2] for k in mapas["prometheus-ficheiros"]["data"]}, regras | {"prometheus.yml", "entrada.yml"})

    def test_a_entrada_publica_escreve_se_na_sonda_e_no_proxy(self):
        """KAM-522: o nome le-se do cluster, e nao se imprime."""
        def cluster(codigo: int, saida: str):
            return mock.Mock(tentar=mock.Mock(return_value=subprocess.CompletedProcess([], codigo, saida, "")))

        limpos = aplicar.configuracoes(RAIZ, SERVICOS)
        mapas = aplicar.configuracoes(RAIZ, SERVICOS)
        with contextlib.redirect_stdout(io.StringIO()) as dito, contextlib.redirect_stderr(dito):
            self.assertTrue(aplicar.escrever_a_entrada(cluster(0, "loja.exemplo.test\n"), mapas))
        self.assertNotIn("exemplo", dito.getvalue())
        alvo = next(v for k, v in mapas["prometheus-ficheiros"]["data"].items() if k.endswith("-entrada.yml"))
        self.assertEqual(json.loads(alvo), [{"targets": ["loja.exemplo.test"]}])
        proxy = next(v for k, v in mapas["proxy-saida-ficheiros"]["data"].items() if k.endswith("-envoy.yaml"))
        self.assertIn('- "loja.exemplo.test:443"', proxy)
        self.assertNotIn(envoy.ENTRADA_POR_ESCREVER, proxy)
        # Sem nome, sem licenca, ou com um texto que nao e um nome: nada muda, diz-se, e a instalacao segue.
        for codigo, saida in ((0, ""), (1, ""), (0, 'a"\n- x.test'), (0, "SEM.pontos/x")):
            with self.subTest(codigo=codigo, saida=saida), contextlib.redirect_stderr(io.StringIO()) as aviso:
                mapas = aplicar.configuracoes(RAIZ, SERVICOS)
                self.assertFalse(aplicar.escrever_a_entrada(cluster(codigo, saida), mapas))
                self.assertEqual(mapas, limpos)
                self.assertIn("fica sem sonda", aviso.getvalue())

    def test_o_nome_publico_chega_ao_cluster_e_troca_os_dois_pods(self):
        """KAM-522: escreve-se antes do resumo; depois dele, o Prometheus e o proxy ficavam com o antigo."""
        def resumos(cluster: Falso) -> dict[str, str]:
            codigo, saida = self.aplicar(cluster)
            self.assertEqual(codigo, 0, saida)
            self.assertNotIn("exemplo", saida)
            return {o["metadata"]["name"]: o["spec"]["template"]["metadata"]["annotations"]["kamba/resumo"]
                    for o in cluster.aplicados if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS}

        com, sem, por_passar = Falso(), Falso(), Falso()
        com.entrada = por_passar.entrada_antiga = "loja.exemplo.test"
        antes, depois = resumos(sem), resumos(com)
        self.assertEqual(depois, resumos(por_passar), "a instalacao de antes do KAM-581 da o mesmo nome")
        self.assertEqual({n for n in antes if antes[n] != depois[n]}, {"prometheus", "proxy-saida"})
        mapa = next(o for o in com.aplicados if o["metadata"]["name"] == "prometheus-ficheiros" and o["kind"] == "ConfigMap")
        self.assertIn("loja.exemplo.test", "".join(mapa["data"].values()))

    def test_nenhum_valor_passa_por_aqui(self):
        """O comando nao escreve Secret nenhum, e o molde de cada servico nao leva um valor."""
        cluster = Falso()
        self.aplicar(cluster)
        self.assertEqual(self.nomes(cluster, "Secret"), [])
        # O Secret nem se le: a API devolvia-o inteiro, valores incluidos, ao `kubectl` daqui.
        self.assertEqual([p for p in cluster.pedidos if "secret" in p or "secrets" in p], [])
        moldes = {o["metadata"]["name"]: o["data"]["segredos.env"]
                  for o in cluster.aplicados if o["kind"] == "ConfigMap" and o["metadata"]["name"].endswith("-segredos")}
        self.assertIn("gwy-segredos", moldes)
        for nome, texto in moldes.items():
            for linha in texto.splitlines():
                if linha.startswith(("#", "IFS= read", "[ ! -r ", "unset ")):
                    continue
                with self.subTest(nome, linha=linha):
                    self.assertRegex(linha, r'^[A-Za-z_][A-Za-z0-9_]*=".*"$')

    def test_um_secret_sem_as_chaves_recusa_antes_de_escrever(self):
        cluster = Falso()
        cluster.chaves = cluster.chaves[1:]
        codigo, saida = self.aplicar(cluster)
        self.assertEqual((codigo, cluster.aplicados), (2, []))
        self.assertIn("corra antes o comando `segredos`", saida)
        self.assertIn(sorted(CLASSIFICACAO.base)[0], saida)

    def test_os_passos_sao_os_do_preparar_staging(self):
        cluster = Falso()
        self.aplicar(cluster)
        jobs = [o for o in cluster.aplicados if o["kind"] == "Job"]
        comandos = [j["spec"]["template"]["spec"]["containers"][0]["args"] for j in jobs]
        self.assertEqual(comandos, [
            ["python", "db/bootstrap.py"],
            ["python", "-m", "alembic", "-c", "db/migrations/alembic.ini", "upgrade", "head"],
            ["python", "db/subscricoes.py"],
            ["python", "db/consentimento_staging.py"],
            ["python", "db/papel_do_chatwoot.py"],
            ["bundle", "exec", "rails", "db:chatwoot_prepare"],
        ])
        self.assertEqual(jobs[0]["spec"]["backoffLimit"], 0)
        self.assertEqual(jobs[5]["spec"]["template"]["spec"]["containers"][0]["image"], SERVICOS["chatwoot"].imagem)
        # A marca sai antes do primeiro passo, e so volta depois do ultimo.
        ordem = [p[:3] if p[0] == "delete" else p[:1] for p in cluster.pedidos]
        self.assertEqual(ordem.count(("delete", "configmap", gerar.MARCA)), 1)
        self.assertLess(ordem.index(("delete", "configmap", gerar.MARCA)), ordem.index(("delete", "job", "passo-1")))
        apagados = [p[2] for p in cluster.pedidos if p[:2] == ("delete", "configmap") and p[2] != gerar.MARCA]
        self.assertEqual(apagados, [f"passo-{i}-segredos" for i in range(1, 7)])
        # O passo da base le do Secret so o que o `preparar_staging` lhe pede.
        itens = [s["secret"]["items"] for v in jobs[0]["spec"]["template"]["spec"]["volumes"]
                 for s in v.get("projected", {}).get("sources", []) if "secret" in s]
        self.assertEqual({i["key"] for i in itens[0]}, set(PASSO.DO_BOOTSTRAP) & set(CLASSIFICACAO.base))
        # A API recusa dois itens com o mesmo caminho: cada passo, cada chave uma vez.
        for job in jobs:
            for volume in job["spec"]["template"]["spec"]["volumes"]:
                caminhos = [i["path"] for s in volume.get("projected", {}).get("sources", [])
                            for i in s.get("secret", {}).get("items", [])]
                self.assertEqual(len(caminhos), len(set(caminhos)), job["metadata"]["name"])

    def test_o_que_rebenta_a_meio_deixa_a_base_por_preparar(self):
        for onde in ("get job", "logs", "exec", "delete job passo-2", "apply"):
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
            espera = modelo["spec"].pop("initContainers")
            self.assertEqual([c["name"] for c in espera], ["espera-pela-base"])
            self.assertEqual(espera[0]["image"], SERVICOS["postgres"].imagem)
            self.assertEqual(espera[0]["securityContext"], gerar.endurecimento(65534, 65534))
            del modelo["spec"]["dnsConfig"], modelo["spec"]["restartPolicy"]
            self.assertEqual(j["spec"]["activeDeadlineSeconds"], aplicar.TEMPO_DO_PASSO)
            self.assertEqual(
                lint._comuns("passo", {"spec": {"template": modelo, "progressDeadlineSeconds": gerar.PRAZO}}), []
            )
            self.assertNotIn(gerar.SAIDA, modelo["metadata"]["labels"])

    def test_cada_passo_que_falha_para_tudo(self):
        casos = {
            "db/bootstrap.py": 1, "alembic": 2, "db/subscricoes.py": 3,
            "db/consentimento_staging.py": 4, "db/papel_do_chatwoot.py": 5, "db:chatwoot_prepare": 6,
        }
        for comando, corridos in casos.items():
            cluster = Falso(falha=comando, registo=f"motivo {VALOR}")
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
            cluster = Falso(falha=falha, registo=VALOR)
            codigo, saida = self.aplicar(cluster)
            with self.subTest(falha):
                self.assertEqual((codigo, len(self.nomes(cluster, "Job"))), (1, sobra))
                self.assertNotIn(VALOR, saida)

    def test_quem_abre_a_base_espera_pela_marca(self):
        """Derivado das redes do compose: quem esta na `data`, menos quem guarda o estado."""
        esperam = {n for n, s in SERVICOS.items() if gerar.espera_pela_base(s)}
        self.assertEqual(
            set(SERVICOS) - esperam,
            {*gerar.ESTADO, "proxy-tls", "proxy-saida", "registo-pg", "prometheus", "alertmanager", "alertas-sms",
             "privacidade", "conversor", "antivirus"},  # KAM-531: sem base
        )

    def test_quem_espera_pela_marca_espera_pela_rede_com_a_imagem_do_postgres(self):
        """KAM-321 e KAM-459: o `pg_isready` da espera vem da imagem do `postgres`, que a release nao muda."""
        cluster = Falso()
        self.aplicar(cluster)
        entradas = {
            o["metadata"]["name"]: o["spec"]["template"]["spec"]["initContainers"]
            for o in cluster.aplicados
            if o["kind"] == "Deployment" and "initContainers" in o["spec"]["template"]["spec"]
        }
        self.assertEqual(set(entradas), {n for n, s in SERVICOS.items() if gerar.espera_pela_base(s)})
        for nome, entrada in entradas.items():
            with self.subTest(nome):
                self.assertEqual(entrada, [gerar.contentor_de_espera(SERVICOS["postgres"].imagem)])

    def test_uma_release_nova_nao_troca_quem_nao_mudou(self):
        """KAM-459: com todas as imagens nossas novas, o modelo do Pod de uma imagem de terceiros e o mesmo.

        Era isto que parava o Chatwoot e o LiteLLM em cada instalacao: a espera pela base levava a imagem da release.
        """
        def modelos(imagens):
            cluster = Falso()
            self.imagens.write_text(json.dumps(imagens), encoding="utf-8")
            codigo, saida = self.aplicar(cluster)
            self.assertEqual(codigo, 0, saida)
            return {
                o["metadata"]["name"]: o["spec"]["template"] for o in cluster.aplicados
                if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS
            }

        lidas = json.loads(self.imagens.read_text(encoding="utf-8"))
        nova = lidas | {k: "registo.exemplo/nova@sha256:" + "f" * 64 for k in IMAGENS}
        antes, depois = modelos(lidas), modelos(nova)
        mudaram = {n for n in antes if antes[n] != depois[n]}
        self.assertEqual(mudaram, {n for n, s in SERVICOS.items() if s.dockerfile})
        self.assertFalse(mudaram & {"chatwoot", "chatwoot-worker", "litellm"})

    def test_uma_forma_que_o_cluster_nao_traduz_levanta(self):
        pilha = aplicar.PilhaDoCluster(Falso(), PASSO, CLASSIFICACAO, IMAGENS, SERVICOS, "192.0.2.53")
        with self.assertRaises(PASSO.Falha):
            pilha.exigir(pilha.compose("stop", "postgres"))
        with self.assertRaises(PASSO.Falha):
            pilha.na_base(("NINGUEM_A_LE",), "x")

    def test_a_senha_da_pagina_dos_gestores_chega_ao_bootstrap_se_o_secret_a_tiver(self):
        """KAM-652: sem ela o `bootstrap` desligava o papel em cada instalacao, sem o dizer."""
        for nome, ha in itertools.product(("KAMBA_SECRET_" + "DB_GESTAO_PASSWORD", "KAMBA_SECRET_" + "DB_GESTAO_PORTEIRO_PASSWORD"), (False, True)):
            cluster = Falso()
            cluster.chaves += [nome] if ha else []
            with self.subTest(nome=nome, ha=ha):
                self.assertEqual(self.aplicar(cluster)[0], 0)
                jobs = [o for o in cluster.aplicados if o["kind"] == "Job"]
                itens = [{i["key"] for v in j["spec"]["template"]["spec"]["volumes"] for s in v.get("projected", {}).get("sources", [])
                          for i in s.get("secret", {}).get("items", [])} for j in jobs]
                # So o primeiro passo, o do `bootstrap`, a le.
                self.assertEqual([nome in i for i in itens], [ha] + [False] * (len(jobs) - 1))
                moldes = json.dumps([o for o in cluster.aplicados if o["kind"] == "ConfigMap" and o["metadata"]["name"] == "passo-1-segredos"])
                self.assertEqual(f"read -r {nome}" in moldes, ha)
                self.assertNotIn(nome + ":?", moldes)

    def test_um_valor_que_muda_troca_o_pod_que_o_le(self):
        def anotacoes(versao: str) -> dict[str, str]:
            cluster = Falso()
            cluster.versoes = {"versao": versao}
            self.aplicar(cluster)
            return {o["metadata"]["name"]: o["spec"]["template"]["metadata"]["annotations"]["kamba/resumo"]
                    for o in cluster.aplicados if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS}

        antes, depois = anotacoes("1"), anotacoes("2")
        mudaram = {n for n in antes if antes[n] != depois[n]}
        # Sem o numero de cada chave, contam todas as que alguem le. O `registo-pg` tem lancador e nao le nenhuma.
        self.assertEqual(mudaram, {n for n, s in SERVICOS.items() if s.com_lancador and valores.molde(s, CLASSIFICACAO)[1]})

    def test_uma_chave_que_muda_so_troca_quem_a_le(self):
        """KAM-610: por servico, e nunca o `litellm` por uma chave que ele nao le."""
        def anotacoes(versao: int, **mudadas: int) -> dict[str, str]:
            cluster = Falso()
            chaves = dict.fromkeys(CLASSIFICACAO.base, 1) | mudadas
            cluster.versoes = {"versao": str(versao), "versoes": json.dumps({"de": versao, "chaves": chaves})}
            self.aplicar(cluster)
            return {o["metadata"]["name"]: o["spec"]["template"]["metadata"]["annotations"]["kamba/resumo"]
                    for o in cluster.aplicados if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS}

        chave = "KAMBA_SECRET_HND_INTERNAL_TOKEN"
        antes, depois = anotacoes(1), anotacoes(2, **{chave: 2})
        leem = {n for n, s in SERVICOS.items() if s.com_lancador and chave in valores.molde(s, CLASSIFICACAO)[1]}
        self.assertEqual({n for n in antes if antes[n] != depois[n]}, leem)
        self.assertNotIn("litellm", leem)

    def test_uma_configuracao_com_outros_valores_so_no_ensaio(self):
        caminho = self.configuracao(KAMBA_DB_NAME="outra")
        codigo, saida = self.correr("--configuracao", str(caminho))
        self.assertEqual((codigo, "outros valores" in saida), (2, True))

    def test_um_molde_que_muda_troca_o_pod(self):
        mapas = {"lancador": {"data": {"x": "y"}}}
        antes = aplicar.resumo("molde", mapas["lancador"]["data"], None)
        self.assertNotEqual(antes, aplicar.resumo("outro molde", mapas["lancador"]["data"], None))
        self.assertEqual(antes, aplicar.resumo("molde", {"x": "y"}, None))

    def test_o_registo_de_uma_falha_sai_redigido(self):
        self.assertEqual(aplicar.redigir(f"x {VALOR} DatabaseError pg8000.core"), "x *** DatabaseError pg8000.core")


    def test_sem_objectos_do_cluster_so_escreve_os_do_espaco(self):
        """KAM-328: o *job* que puxa so tem `Role`; os objectos sem espaco ficam com o operador."""
        cluster = Falso()
        codigo, saida = self.aplicar(cluster, "--sem-objectos-do-cluster")
        self.assertEqual(codigo, 0, saida)
        self.assertEqual([o for o in cluster.aplicados if aplicar.do_cluster(o)], [])
        self.assertEqual({o["metadata"]["namespace"] for o in cluster.aplicados}, {gerar.ESPACO})
        # O registo diz quais saltou, e sao os que a forma completa escreve.
        completo = Falso()
        self.aplicar(completo)
        saltados = sorted(f"{o['kind']}/{o['metadata']['name']}" for o in completo.aplicados if aplicar.do_cluster(o))
        self.assertIn("Namespace/kamba-staging", saltados)
        self.assertTrue(any(s.startswith("ClusterRole/") for s in saltados))
        for nome in saltados:
            self.assertIn(nome, saida)
        # O `00-espaco.yaml` so tem o Namespace: a `List` vazia nao chega ao `kubectl`.
        self.assertEqual(len([p for p in cluster.pedidos if p[0] == "apply"]),
                         len([p for p in completo.pedidos if p[0] == "apply"]) - 1)

    def test_um_objecto_sem_espaco_e_do_cluster(self):
        self.assertTrue(aplicar.do_cluster({"kind": "PriorityClass", "metadata": {"name": "x"}}))
        self.assertTrue(aplicar.do_cluster({"kind": "ClusterRole", "metadata": {"name": "x", "namespace": "y"}}))
        self.assertFalse(aplicar.do_cluster({"kind": "List", "metadata": {}}))
        self.assertFalse(aplicar.do_cluster({"kind": "ConfigMap", "metadata": {"name": "x", "namespace": "y"}}))

    def test_a_api_le_se_pelo_nome(self):
        cluster = Falso()
        self.aplicar(cluster)
        self.assertIn(("get", "endpointslice", "kubernetes", "-n", "default", "-o", "json"), cluster.pedidos)
        self.assertFalse([p for p in cluster.pedidos if "-l" in p and "endpointslice" in " ".join(p)])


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

    def test_o_deployment_que_nao_fica_pronto_e_nomeado(self):
        """KAM-422: o erro diz qual Deployment, o prazo e a ultima linha do kubectl, redigida."""
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 120)
        saida = 'Waiting for deployment "agr" rollout\nerror: timed out waiting for the condition abc123def456ghi789jkl0'
        respostas = [subprocess.CompletedProcess([], 0, "ok", ""), subprocess.CompletedProcess([], 1, saida, "")]
        with mock.patch.object(subprocess, "run", side_effect=respostas):
            with self.assertRaises(aplicar.Falhou) as erro:
                cluster.prontos(["gwy", "agr"])
        mensagem = str(erro.exception)
        self.assertIn("deployment/agr nao ficou pronto em 120 s", mensagem)
        self.assertIn("error: timed out waiting for the condition", mensagem)
        self.assertNotIn("abc123def456ghi789jkl0", mensagem)
        self.assertNotIn("gwy", mensagem)

    def _vivo(self, sondas: dict) -> str:
        return json.dumps({"kind": "List", "items": [{"metadata": {"name": "agr"}, "spec": {"template": {"spec": {
            "containers": [{"name": "lado"}, {"name": "agr", **sondas}]}}}}]})

    def _alinhar(self, vivas: dict, novas: dict) -> list[list[str]]:
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 1)
        novo = {"kind": "Deployment", "metadata": {"name": "agr"}, "spec": {"template": {"spec": {
            "containers": [{"name": "agr", **novas}]}}}}
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, self._vivo(vivas), "")
            cluster.alinhar_sondas([{"kind": "ConfigMap", "metadata": {"name": "x"}}, novo])
        return [c.args[0][7:] for c in run.call_args_list]

    def test_a_sonda_que_muda_de_tipo_troca_se_antes_do_apply(self):
        """KAM-423: o `exec` que o `rollout undo` deixou a outro dono sai por um `replace`."""
        http = {"httpGet": {"path": "/healthz", "port": 8000}, "periodSeconds": 30}
        pedidos = self._alinhar({"readinessProbe": {"exec": {"command": ["node"]}}, "livenessProbe": dict(http)},
                                {"readinessProbe": http, "livenessProbe": http})
        self.assertEqual(pedidos[0][:3], ["get", "deployment", "agr"])
        (patch,) = pedidos[1:]
        self.assertEqual(patch[:5], ["patch", "deployment", "agr", "--type", "json"])
        self.assertIn(aplicar.GESTOR, patch)
        # So a que muda de tipo, e no indice do contentor vivo (o segundo).
        self.assertEqual(json.loads(patch[-1]), [
            {"op": "replace", "path": "/spec/template/spec/containers/1/readinessProbe", "value": http}])

    def test_a_sonda_que_a_release_deixa_de_trazer_tira_se(self):
        """KAM-469: depois de um `rollout undo` ela e de outro dono, e o `apply` nao a tirava."""
        http = {"httpGet": {"path": "/healthz", "port": 8000}}
        pedidos = self._alinhar({"readinessProbe": http, "startupProbe": http}, {"readinessProbe": http})
        self.assertEqual(json.loads(pedidos[1][-1]), [
            {"op": "remove", "path": "/spec/template/spec/containers/1/startupProbe"}])

    def test_a_sonda_do_mesmo_tipo_fica_para_o_apply(self):
        http = {"httpGet": {"path": "/healthz", "port": 8000}}
        pedidos = self._alinhar({"readinessProbe": {"httpGet": {"path": "/", "port": 1}}}, {"readinessProbe": http})
        self.assertEqual([p[0] for p in pedidos], ["get"])

    def test_as_formas_da_saida_do_get(self):
        """Vazia (nenhum existe), um objecto so (um nome) e um sidecar vivo com sonda que a release nao traz."""
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 1)
        novo = {"kind": "Deployment", "metadata": {"name": "agr"}, "spec": {"template": {"spec": {
            "containers": [{"name": "agr", "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8000}}}]}}}}
        sozinho = json.dumps({"kind": "Deployment", "metadata": {"name": "agr"}, "spec": {"template": {"spec": {
            "containers": [{"name": "velho", "readinessProbe": {"exec": {"command": ["x"]}}},
                           {"name": "agr", "readinessProbe": {"exec": {"command": ["node"]}}}]}}}})
        for saida, esperados in (("", ["get"]), (sozinho, ["get", "patch"])):
            with mock.patch.object(subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, saida, "")
                cluster.alinhar_sondas([novo])
            pedidos = [c.args[0][7:] for c in run.call_args_list]
            self.assertEqual([p[0] for p in pedidos], esperados)
        self.assertEqual([t["path"] for t in json.loads(pedidos[1][-1])],
                         ["/spec/template/spec/containers/1/readinessProbe"])

    def test_sem_deployments_nao_se_le_nada(self):
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 1)
        with mock.patch.object(subprocess, "run") as run:
            cluster.alinhar_sondas([{"kind": "ConfigMap", "metadata": {"name": "x"}}])
        run.assert_not_called()

    def test_o_aplicar_alinha_antes_de_escrever(self):
        cluster = Falso()
        cluster.aplicar([{"kind": "Deployment", "metadata": {"name": "agr"}, "spec": {}}])
        self.assertEqual([p[:2] for p in cluster.pedidos], [("get", "deployment"), ("apply", "--server-side")])

    def test_a_espera_e_por_replica(self):
        """KAM-424: um Deployment de duas replicas tem o dobro da espera; um sem replicas ditas, uma."""
        cluster = Falso()
        cluster.espera = 120
        cluster.aplicar([{"kind": "Deployment", "metadata": {"name": "gwy"}, "spec": {"replicas": 2}},
                         {"kind": "Deployment", "metadata": {"name": "idx"}, "spec": {"replicas": 1}}])
        cluster.prontos(["gwy", "idx", "dns"])
        prazos = {p[2]: p[3] for p in cluster.pedidos if p[:2] == ("rollout", "status")}
        self.assertEqual(prazos, {"deployment/gwy": "--timeout=240s", "deployment/idx": "--timeout=120s",
                                  "deployment/dns": "--timeout=120s"})

    def test_so_espera_mais_por_quem_arranca_com_o_antigo_a_servir(self):
        """KAM-567: o `litellm` passou dos 120 s em `staging`. Quem para para trocar nao ganha tempo: era tempo parado."""
        cluster = Falso()
        cluster.espera = 120
        cluster.prontos(["litellm", "chatwoot"])
        self.assertEqual({p[2]: p[3] for p in cluster.pedidos if p[:2] == ("rollout", "status")},
                         {"deployment/litellm": "--timeout=360s", "deployment/chatwoot": "--timeout=120s"})
        self.assertLessEqual(set(gerar.ESPERAS), gerar.SOBREPOEM)

    def test_a_falha_diz_a_espera_dada(self):
        cluster = aplicar.Cluster(self.kubeconfig, "ensaio", 120)
        cluster.replicas_pedidas = {"gwy": 2}
        with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "x", "")) as run:
            with self.assertRaises(aplicar.Falhou) as erro:
                cluster.prontos(["gwy"])
        self.assertIn("deployment/gwy nao ficou pronto em 240 s", str(erro.exception))
        # O processo nao morre antes do `--timeout` do `kubectl` (achado da revisao).
        self.assertEqual(run.call_args.kwargs["timeout"], 300)

    def test_as_replicas_acumulam_entre_escritas(self):
        """A reversao chama o `prontos` depois de varias escritas: as replicas da primeira contam."""
        cluster = Falso()
        cluster.espera = 120
        cluster.aplicar([{"kind": "Deployment", "metadata": {"name": "gwy"}, "spec": {"replicas": 2}}])
        cluster.aplicar([{"kind": "Deployment", "metadata": {"name": "idx"}, "spec": {"replicas": 1}}])
        cluster.prontos(["gwy"])
        self.assertIn(("rollout", "status", "deployment/gwy", "--timeout=240s"), cluster.pedidos)

    def test_um_trabalho_que_nao_acaba(self):
        cluster = Falso()
        pilha = aplicar.PilhaDoCluster(cluster, PASSO, CLASSIFICACAO, IMAGENS, SERVICOS, "x", intervalo=0)
        with mock.patch.object(Falso, "exigir", return_value="{}"), self.assertRaises(aplicar.Falhou):
            pilha._esperar("passo-1", tempo=0.01)


def _com(cluster: Falso):
    original = aplicar.correr
    return lambda raiz, opcoes: original(raiz, opcoes, cluster_de=lambda *_: cluster)



class TestNaPrincipal(unittest.TestCase):
    """KAM-350: so se aplica o que ja fundiu. Um repositorio de ensaio com a principal e um ramo por cima."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.git("init", "-q")
        (self.raiz / "a").write_text("1", encoding="utf-8")
        self.git("add", "a")
        self.git("commit", "-qm", "fundido")
        self.fundido = self.git("rev-parse", "HEAD")
        self.git("update-ref", aplicar.PRINCIPAL, self.fundido)
        self.git("commit", "-q", "--allow-empty", "-m", "por fundir")
        self.por_fundir = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.raiz), "-c", "user.name=x", "-c", "user.email=x@x.test",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    def exigir(self, commit: str | None) -> None:
        aplicar.exigir_na_principal(self.raiz, {} if commit is None else {"commit": commit})

    def test_o_que_fundiu_passa(self):
        self.git("checkout", "-q", self.fundido)
        self.exigir(self.fundido)

    def test_recusas(self):
        # Cada caso com a sua razao: um Recusado de outro sitio nao conta (revisao, M4).
        casos = {
            "imagens de um ramo por fundir": (self.fundido, self.por_fundir, r"as imagens .* nao estao em"),
            "HEAD num ramo por fundir": (self.por_fundir, self.fundido, r"o HEAD .* nao estao em"),
            "sem commit": (self.fundido, None, "nao diz de que commit"),
            "commit vazio": (self.fundido, "", "nao diz de que commit"),
            "commit que nao e um sha": (self.fundido, "--all", "nao diz de que commit"),
            "commit desconhecido": (self.fundido, "f" * 40, r"as imagens .* nao estao em"),
        }
        for caso, (head, commit, razao) in casos.items():
            with self.subTest(caso):
                self.git("checkout", "-q", head)
                with self.assertRaisesRegex(aplicar.Recusado, razao):
                    self.exigir(commit)

    def test_arvore_suja_recusa(self):
        self.git("checkout", "-q", self.fundido)
        (self.raiz / "a").write_text("2", encoding="utf-8")
        with self.assertRaisesRegex(aplicar.Recusado, "por committar"):
            self.exigir(self.fundido)

    def test_ficheiro_por_versionar_recusa(self):
        self.git("checkout", "-q", self.fundido)
        (self.raiz / "novo").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(aplicar.Recusado, "por committar"):
            self.exigir(self.fundido)

    def test_sem_repositorio_recusa(self):
        with tempfile.TemporaryDirectory() as fora, self.assertRaisesRegex(aplicar.Recusado, "nao le a arvore"):
            aplicar.exigir_na_principal(Path(fora), {"commit": self.fundido})


def _imagens() -> dict[str, str]:
    origens = {s.dockerfile for s in SERVICOS.values() if s.dockerfile} | {aplicar.DB}
    return {o: f"ghcr.io/x/i{n}@sha256:{'a' * 64}" for n, o in enumerate(sorted(origens))}


class TestArvoreDaRelease(unittest.TestCase):
    """KAM-350, o defeito: na imagem de release nao ha `git` nem `.git`, e o `puxar` recusava tudo.

    Ai a principal prova-se pela atestacao do *workflow* de `main`, cujo predicado e o
    `release.json` da raiz da arvore; a guarda confere que se aplica o que ele diz.
    """

    COMMIT = "c" * 40

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.fora = Path(pasta.name)
        self.arvore = self.fora / "kamba"
        self.arvore.mkdir()
        self.imagens = _imagens()
        self.release({"commit": self.COMMIT, "imagens": self.imagens})
        (self.fora / "token").write_text("x", encoding="utf-8")
        pod = mock.patch.object(aplicar, "CONTA_DO_POD", self.fora / "token")
        pod.start()
        self.addCleanup(pod.stop)

    def release(self, conteudo: object) -> None:
        (self.arvore / aplicar.RELEASE).write_text(json.dumps(conteudo), encoding="utf-8")

    def test_as_imagens_da_release_passam_com_e_sem_commit(self):
        aplicar.exigir_na_principal(self.arvore, dict(self.imagens))
        aplicar.exigir_na_principal(self.arvore, {**self.imagens, "commit": self.COMMIT})

    def test_recusas(self):
        outra = {**self.imagens, aplicar.DB: f"ghcr.io/x/outra@sha256:{'b' * 64}"}
        casos = {
            "imagens que nao sao as da release": ({"commit": self.COMMIT, "imagens": self.imagens}, outra, "nao sao as do"),
            "imagens de outro commit": ({"commit": self.COMMIT, "imagens": self.imagens},
                                        {**self.imagens, "commit": "d" * 40}, "e a release do"),
            # O *workflow* poe `{}` num PR, que nao se publica: nunca e uma release de `main`.
            "release.json de um PR": ({}, self.imagens, "nao diz de que commit"),
            "commit que nao e um sha": ({"commit": "main", "imagens": self.imagens}, self.imagens, "nao diz de que commit"),
            "release.json que nao e um objecto": ([], self.imagens, "nao diz de que commit"),
        }
        for caso, (release, imagens, razao) in casos.items():
            with self.subTest(caso):
                self.release(release)
                with self.assertRaisesRegex(aplicar.Recusado, razao):
                    aplicar.exigir_na_principal(self.arvore, imagens)

    def test_release_json_ilegivel_recusa(self):
        (self.arvore / aplicar.RELEASE).write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(aplicar.Recusado, "nao se le"):
            aplicar.exigir_na_principal(self.arvore, self.imagens)

    def test_com_git_a_guarda_e_a_do_git_mesmo_com_release_json(self):
        # Um `release.json` posto a mao numa copia de trabalho nao salta a guarda do git.
        (self.arvore / ".git").write_text("gitdir: /nao/existe\n", encoding="utf-8")
        with self.assertRaisesRegex(aplicar.Recusado, "git"):
            aplicar.exigir_na_principal(self.arvore, self.imagens)

    def test_fora_do_pod_a_guarda_e_a_do_git(self):
        # Um `git archive` com um `release.json` copiado a mao, na maquina do operador.
        (self.fora / "token").unlink()
        with mock.patch.dict(os.environ, {"PATH": str(self.fora)}), \
                self.assertRaisesRegex(aplicar.Recusado, "o git nao corre"):
            aplicar.exigir_na_principal(self.arvore, self.imagens)

    def test_o_aplicar_corre_no_ambiente_da_imagem_de_release(self):
        """A arvore como o *workflow* a poe na imagem, sem `git` no PATH, ate ao cluster.

        E o ensaio que teria apanhado o defeito: sem o `release.json` (a guarda de antes) a
        mesma corrida recusa por falta do `git`.
        """
        listados = subprocess.run(
            # O que o *workflow* arquiva, menos o que o `.dockerignore` da raiz tira da imagem.
            ["git", "-C", str(RAIZ), "ls-files", "-z", "--", ".", ":(exclude)docs", ":(exclude)specs",
             ":(exclude).github", ":(exclude).claude", ":(exclude,glob)*.md"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8").split("\0")
        for nome in filter(None, listados):
            if (RAIZ / nome).is_file():
                (self.arvore / nome).parent.mkdir(parents=True, exist_ok=True)
                (self.arvore / nome).write_bytes((RAIZ / nome).read_bytes())
        (self.fora / "imagens.json").write_text(json.dumps(self.imagens), encoding="utf-8")
        (self.fora / "kubeconfig").write_text("x", encoding="utf-8")
        sem_git = self.fora / "bin"
        sem_git.mkdir()
        analisador = argparse.ArgumentParser()
        aplicar.argumentos(analisador)
        # A chamada do `puxar` (`tools/release/puxar.py`): as imagens do `release.json`, sem `commit`.
        opcoes = analisador.parse_args([
            "--ambiente", "staging", "--kubeconfig", str(self.fora / "kubeconfig"), "--contexto", "c",
            "--imagens", str(self.fora / "imagens.json"), "--sem-objectos-do-cluster",
        ])

        class Chegou(Exception):
            pass

        def ao_cluster(*_):
            raise Chegou

        with mock.patch.dict(os.environ, {"PATH": str(sem_git)}):
            with self.assertRaises(Chegou):
                aplicar.correr(self.arvore, opcoes, cluster_de=ao_cluster)
            (self.arvore / aplicar.RELEASE).unlink()
            with self.assertRaisesRegex(aplicar.Recusado, "o git nao corre"):
                aplicar.correr(self.arvore, opcoes, cluster_de=ao_cluster)


class TestFormaDaLoja(unittest.TestCase):
    """A forma de antes do KAM-294, que o `db/loja_staging.py` (KAM-276) ainda usa.

    A loja traz os valores num ficheiro de ambiente e escreve um Secret proprio por trabalho;
    sem esta porta, o gate 8 dava 37 erros na integracao com a `main` (AttributeError no
    `ler_valores`, TypeError no `trabalho`).
    """

    def test_sem_chaves_o_trabalho_monta_o_segredo_proprio_e_nao_espera(self):
        job = aplicar.trabalho("loja-1", "img", ["x"], "10.0.0.10", (1000, 1000), [], ("data",), {})
        spec = job["spec"]["template"]["spec"]
        self.assertNotIn("initContainers", spec)
        fontes = next(v for v in spec["volumes"] if v["name"] == "segredos")["projected"]["sources"]
        self.assertEqual(fontes, [{"secret": {"name": "loja-1-segredos"}}, {"configMap": {"name": "lancador"}}])

    def test_com_chaves_o_trabalho_le_o_secret_da_pilha(self):
        job = aplicar.trabalho("passo-1", "img", ["x"], "10.0.0.10", (1000, 1000), [], ("data",), {}, ["A"])
        spec = job["spec"]["template"]["spec"]
        self.assertIn("initContainers", spec)
        fontes = next(v for v in spec["volumes"] if v["name"] == "segredos")["projected"]["sources"]
        self.assertEqual(fontes[1]["secret"]["name"], valores.SEGREDO)

    def test_o_segredo_proprio_leva_o_ficheiro_inteiro(self):
        s = aplicar._segredo("loja-1-segredos", "A=1\n")
        self.assertEqual((s["kind"], s["metadata"]["name"]), ("Secret", "loja-1-segredos"))
        self.assertEqual(s["data"], {"segredos.env": "QT0xCg=="})

    def test_a_pilha_sem_classificacao_nao_traz_valores(self):
        pilha = aplicar.PilhaDoCluster(Falso(), object(), None, {}, {}, "10.0.0.10")
        self.assertEqual((pilha.valores, pilha.resolvedor), ({}, "10.0.0.10"))

    def test_ler_valores_le_o_ficheiro(self):
        with tempfile.TemporaryDirectory() as pasta:
            f = Path(pasta) / "v.env"
            f.write_text("KAMBA_ENV=staging\nKAMBA_DB_NAME=kamba\n", encoding="utf-8")
            lidos = aplicar.ler_valores(RAIZ, f)
        self.assertEqual(lidos["KAMBA_DB_NAME"], "kamba")
        with self.assertRaises(aplicar.Recusado):
            aplicar.ler_valores(RAIZ, Path("nao/existe.env"))

if __name__ == "__main__":
    unittest.main()
