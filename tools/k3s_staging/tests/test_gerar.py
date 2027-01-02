"""O leitor do compose, o YAML dos manifestos e o gerador (KAM-272)."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import shutil
import tempfile
import unittest
from pathlib import Path

from k3s_staging import cli, fonte, gerar, yaml_estrito
from k3s_staging.ambiente import PROD, STAGING
from release import staging
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]


def correr(*args: str) -> tuple[int, str]:
    saida, erro = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
        codigo = cli.main(list(args))
    return codigo, saida.getvalue() + erro.getvalue()


class TestYaml(unittest.TestCase):
    def test_ida_e_volta(self):
        valor = {
            "a": [{"b": 1, "c": [True, None, "x: y # z"]}, "- n", {"d": {}}, []], "0-x.sh": 'uma "aspa"\ne linha',
            "kamba/rede-app": "sim",
        }
        self.assertEqual(yaml_estrito.ler(yaml_estrito.escrever(valor, "cabeca\n\nduas")), valor)

    def test_recusa_outra_forma(self):
        for texto in (
            "", "a: &x 1", "a: nu", "a: {b: 1}", "a:\n", "a:\n    b: 1", "a: 1\na: 2", "a: 1\n  b: 2", "- a\nb: 1", "? x",
        ):
            with self.subTest(texto), self.assertRaises(yaml_estrito.YamlRecusado):
                yaml_estrito.ler(texto)
        with self.assertRaises(yaml_estrito.YamlRecusado):
            yaml_estrito.escrever("x")

    def test_o_supply_chain_le_cada_imagem(self):
        """Uma `image:` que o leitor do gate nao visse ficava por conferir."""
        for ficheiro in sorted((RAIZ / gerar.MANIFESTOS).glob("*.yaml")):
            texto = ficheiro.read_text(encoding="utf-8")
            vistas = [n.texto() for n in arvore_yaml.ler(texto).todos() if n.chave == "image"]
            self.assertEqual(len(vistas), texto.count("image: "), ficheiro.name)
            for imagem in vistas:
                self.assertRegex(imagem, r"@sha256:[0-9a-f]{64}$")


class TestFonte(unittest.TestCase):
    def test_le_o_que_o_compose_diz(self):
        servicos = fonte.ler(RAIZ)
        self.assertEqual((servicos["queue"].uid, servicos["queue"].gid), (999, 1000))
        self.assertEqual(servicos["registo-pg"].grupos, (999,))
        self.assertEqual(servicos["onboarding-provisionamento"].memoria_mib, 54)
        self.assertEqual(servicos["gwy"].comando, ("node", "services/gwy/src/server.ts"))
        self.assertEqual(servicos["gwy"].entrada[:2], fonte.LANCADOR)
        self.assertEqual(servicos["proxy-tls"].porta_publica, 8443)
        self.assertEqual(servicos["chatwoot"].tmpfs[1], ("/app/tmp", "256Mi"))
        self.assertIn('requirepass "${KAMBA_SECRET_QUEUE_PASSWORD}"\nFIM', servicos["queue"].comando[2])
        self.assertNotIn("\n", servicos["gwy"].sonda[2])
        self.assertIn("KAMBA_QUEUE_URL", servicos["gwy"].do_deploy)
        self.assertEqual(servicos["gwy"].literais["KAMBA_AMBIENTE"], "staging")

    def test_a_entrada_que_prod_nao_lanca(self):
        """A dos Node le-se de `prod`, e a do `registo-pg` e a dos outros da imagem do AGR."""
        prod = fonte.entradas_de_prod(RAIZ)
        # KAM-428: os tres que so `staging` tinha arrancam em `prod` como os outros.
        nossos = ("gwy", "com", "worker-canal-entrada", "worker-canal-hnd", "pay", "com-pagamentos",
                  "com-reembolsos", "gwy-canais", "alertas-sms")  # os tres ultimos desde o KAM-592
        self.assertEqual({prod[n] for n in nossos}, {("/usr/local/bin/docker-entrypoint.sh",)})
        self.assertEqual(set(fonte.ENTRADAS), {"registo-pg", "gestao", "gestao-porteiro"})  # KAM-653: a pagina dos gestores so entra em `prod` por ordem
        self.assertEqual({prod["idx"], prod["offboarding-dados"]}, {fonte.ENTRADAS["registo-pg"]})

    def test_uma_forma_nova_levanta(self):
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            for c in (fonte.COMPOSE, fonte.PROD, fonte.LISTA):
                (raiz / c).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(RAIZ / c, raiz / c)
            shutil.copytree(RAIZ / "services/gwy", raiz / "services/gwy", ignore=shutil.ignore_patterns("node_modules"))
            for servico in ("com", "onboarding-web", "agr", "worker-canal", "pay"):
                (raiz / "services" / servico).mkdir()
                shutil.copy(RAIZ / f"services/{servico}/Dockerfile", raiz / f"services/{servico}/Dockerfile")
            alvo = raiz / fonte.COMPOSE
            original = alvo.read_text(encoding="utf-8")
            fonte.ler(raiz)
            for antes, depois in (
                ("    user: \"1000:1000\"\n", "    user: \"1000:1000\"\n    privileged: true\n"),
                ('      - "443:8443"', '      - "80:8080"'),
                ("    mem_limit: 512m", "    mem_limit: 1t"),
                ('  user: "node"', '  user: "outro"'),
                ('      test: ["CMD", "wget"', '      test: ["NONE", "wget"'),
                ("      - ./staging/Caddyfile:/etc/caddy/Caddyfile:ro", "      - ./staging/Caddyfile:/etc/caddy/Caddyfile:z"),
            ):
                self.assertIn(antes, original)
                alvo.write_text(original.replace(antes, depois, 1), encoding="utf-8")
                with self.subTest(depois), self.assertRaises((fonte.FormaDesconhecida, KeyError)):
                    fonte.ler(raiz)
            # KAM-257: a `entrypoint` de staging que nao e a de prod sem o lancador. O manifesto usa a
            # de prod, e uma linha a menos aqui era um arranque que o k3s nao corria.
            antes = "        unset KAMBA_SECRET_STORAGE_GRPC_TLS\n"
            self.assertEqual(original.count(antes), 1)
            alvo.write_text(original.replace(antes, ""), encoding="utf-8")
            with self.assertRaisesRegex(fonte.FormaDesconhecida, "`seaweedfs`: a `entrypoint` de staging"):
                fonte.ler(raiz)


class TestAntivirus(unittest.TestCase):
    """KAM-531: o `/init` da imagem morre sem capacidades, e um volume na pasta das assinaturas tapa as que ela traz."""

    def test_corre_o_nosso_arranque_e_nao_tapa_as_assinaturas(self):
        objectos = yaml_estrito.ler((RAIZ / gerar.MANIFESTOS / "antivirus.yaml").read_text(encoding="utf-8"))["items"]
        contentor = next(o for o in objectos if o["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(contentor["command"], ["sh", "/etc/kamba/antivirus/arranque.sh"])
        self.assertNotIn("args", contentor)
        self.assertNotIn("/var/lib/clamav", [m["mountPath"] for m in contentor["volumeMounts"]])
        # O pedido de CPU e o peso dele quando o no esta cheio; o tecto e o do compose.
        self.assertEqual((contentor["resources"]["requests"]["cpu"], contentor["resources"]["limits"]["cpu"]), ("500m", "1000m"))

    def test_o_litellm_pede_cpu_que_chegue_para_arrancar_a_tempo(self):
        """KAM-567: com um decimo do tecto, um no cheio passava os 120 s da instalacao."""
        for pasta in ("staging", "prod"):
            objectos = yaml_estrito.ler((RAIZ / f"infra/k3s/{pasta}/manifestos/litellm.yaml").read_text(encoding="utf-8"))["items"]
            contentor = next(o for o in objectos if o["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]
            self.assertEqual(contentor["resources"]["requests"]["cpu"], "1000m")


class TestSondaHttp(unittest.TestCase):
    """KAM-421: o GET da sonda do compose vira `httpGet` so quando o `kubelet` chega a porta."""

    SERVICOS = fonte.ler(RAIZ)

    def test_os_do_no_medido(self):
        """Os nossos que responderam 200 ao GET no IP do Pod (medido no no a 2026-12-22); dos de terceiros, so o litellm (KAM-567)."""
        com_http = {n: s.sonda_http for n, s in self.SERVICOS.items() if s.sonda_http}
        self.assertEqual(com_http["agr"], ("/healthz", 8000))
        self.assertEqual(com_http["onboarding-provisionamento"], ("/healthz", 3015))
        self.assertEqual(com_http["worker-canal-ponte-agr"], ("/healthz", 3194))
        self.assertEqual(len(com_http), 25)  # KAM-654: o `gestao-porteiro`; KAM-653: a `gestao`; KAM-567: o `litellm`; KAM-531: o `conversor`; os 18 do no, 21 contentores com as replicas, o `com-reembolsos` do KAM-404, o `gwy-canais` do KAM-515 e o `alertas-sms` do KAM-527
        self.assertEqual(com_http["litellm"], ("/health/liveliness", 4000))
        # Presos ao 127.0.0.1, ou sem GET: ficam com o `exec`.
        for nome in ("proxy-tls", "prometheus", "postgres", "queue", "chatwoot-worker"):
            self.assertIsNone(self.SERVICOS[nome].sonda_http, nome)

    def test_nenhum_get_a_si_mesmo_fica_calado_no_exec(self):
        """Uma sonda nova de forma que o leitor nao conhece avermelha aqui, em vez de cair no `exec`."""
        for nome, servico in self.SERVICOS.items():
            if servico.literais.get("HOST") == "0.0.0.0" and "127.0.0.1" in " ".join(servico.sonda):
                self.assertIsNotNone(servico.sonda_http, nome)

    def test_sem_host_de_todas_as_interfaces_fica_o_exec(self):
        gwy = self.SERVICOS["gwy"]
        literais = {k: v for k, v in gwy.literais.items() if k != "HOST"}
        sem_host = dataclasses.replace(gwy, literais=literais)
        self.assertIsNone(sem_host.sonda_http)
        self.assertIn("exec", gerar._sonda(sem_host))
        self.assertIsNone(dataclasses.replace(gwy, literais=literais | {"HOST": "127.0.0.1"}).sonda_http)

    def test_a_porta_do_ambiente_ganha_a_omissao(self):
        agr = self.SERVICOS["agr"]
        self.assertEqual(dataclasses.replace(agr, literais=agr.literais | {"PORT": "8123"}).sonda_http, ("/healthz", 8123))

    def test_a_forma_e_os_tempos(self):
        sonda = gerar._sonda(self.SERVICOS["gwy"])
        self.assertEqual(sonda, {
            "httpGet": {"path": "/healthz", "port": 3000}, "failureThreshold": self.SERVICOS["gwy"].sonda_tempos["retries"],
            "periodSeconds": 30, "timeoutSeconds": 10,
        })
        postgres = gerar._sonda(self.SERVICOS["postgres"])
        self.assertEqual((postgres["periodSeconds"], postgres["timeoutSeconds"]), (30, 10))
        self.assertNotIn("httpGet", postgres)

    def test_rapida_so_no_arranque_e_so_por_http(self):
        """KAM-469: a de prontidao fica com os 30 s do KAM-421, e os `exec`, que pesaram no no, sem sonda de arranque."""
        for nome, servico in self.SERVICOS.items():
            with self.subTest(nome):
                arranque = gerar._sonda_de_arranque(servico)
                self.assertEqual(gerar._sonda(servico)["periodSeconds"], 30)
                if nome == gerar.BORDA_SERVICO:
                    # KAM-490: a excepcao, um `exec` so ate a primeira resposta.
                    self.assertEqual((arranque["periodSeconds"], arranque["failureThreshold"]), (3, 300))
                elif nome == gerar.ANTIVIRUS:
                    # KAM-531: a outra, pela mesma razao. Pergunta o mesmo que a de prontidao.
                    self.assertEqual((arranque["periodSeconds"], arranque["failureThreshold"]), (3, 300))
                    self.assertEqual(arranque["exec"], gerar._sonda(servico)["exec"])
                elif servico.sonda_http is None:
                    self.assertIsNone(arranque)
                else:
                    self.assertEqual(arranque["periodSeconds"], 3)
                    self.assertEqual(arranque["httpGet"], gerar._sonda(servico)["httpGet"])

    def test_um_arranque_que_cabe_numa_instalacao_nunca_e_reiniciado(self):
        """A `startupProbe` esgotada reinicia o contentor: o prazo dela fica acima do que a instalacao espera, com folga."""
        prazo = gerar.PERIODO_DO_ARRANQUE * gerar.TENTATIVAS_DO_ARRANQUE
        self.assertEqual(prazo, 900)
        self.assertGreaterEqual(prazo, 3 * staging.ESPERA_S * max(s.replicas for s in self.SERVICOS.values()))


class TestGerar(unittest.TestCase):
    def test_os_versionados_sao_os_gerados(self):
        self.assertEqual(gerar.gerar(RAIZ, escrever=False), [])
        self.assertEqual(correr("--root", str(RAIZ), "gerar", "--verificar")[0], 0)
        self.assertEqual(correr("--root", str(RAIZ), "check"), (0, "k3s_staging: conforme\n"))

    def test_a_borda_do_cluster_e_a_do_compose_mais_a_confianca(self):
        borda = (RAIZ / gerar.BORDA).read_text(encoding="utf-8")
        compose = (RAIZ / "infra/compose/staging/Caddyfile").read_text(encoding="utf-8")
        self.assertEqual(borda.count(gerar.CONFIANCA), 1)
        self.assertEqual(borda.replace(gerar.CONFIANCA, "").partition("#\n")[2], compose)

    def test_as_diferencas_sao_as_da_lista(self):
        """O que o manifesto diz diferente do compose e o que esta em duas tabelas, e mais nada."""
        self.assertEqual(set(STAGING.comandos), {("prometheus", "--storage.tsdb.retention.time=15d")})
        # O valor, e nao so a chave: e o que diz que endereco conta para os limites de pedidos.
        self.assertEqual(STAGING.literais, {
            ("onboarding-web", "ONBOARDING_PROXIES_DE_CONFIANCA"): ("1", "2"),
            # KAM-499: a releitura corre em staging desde 2026-12-26, e o alerta tem de o saber.
            ("onboarding-lote", "KAMBA_RELEITURA_DOS_CONTEUDOS"): ("desligada", "ligada"),
            # KAM-533: o mesmo, da verificacao dos pagamentos.
            ("onboarding-lote", "KAMBA_VERIFICACAO_DOS_PAGAMENTOS"): ("desligada", "ligada"),
            # KAM-044: o mesmo, da reconciliacao das encomendas.
            ("onboarding-lote", "KAMBA_RECONCILIACAO_DAS_ENCOMENDAS"): ("desligada", "ligada"),
            # KAM-507: a rota interna do lote, como em `prod`.
            ("onboarding-lote", "LOTE_INTERNO_HOST"): ("onboarding-lote-interno", "0.0.0.0"),
            ("onboarding-web", "ONBOARDING_LOTE_INTERNO_URL"): (
                "http://onboarding-lote-interno:3015", "http://onboarding-lote:3015",
            ),
        })
        texto = (RAIZ / gerar.MANIFESTOS / "onboarding-web.yaml").read_text(encoding="utf-8")
        self.assertIn('name: "ONBOARDING_PROXIES_DE_CONFIANCA"\n                  value: "2"\n', texto)
        self.assertEqual(set(STAGING.trocados), {"./envoy/envoy.yaml", "./staging/Caddyfile"})

    def test_o_resolvedor_so_conhece_o_cluster(self):
        self.assertNotIn("forward", gerar.COREFILE)
        self.assertIn(f"namespaces {gerar.ESPACO}\n", gerar.COREFILE)
        self.assertIn("rcode NXDOMAIN", gerar.COREFILE)

    def test_so_cinco_se_sobrepoem_entre_os_de_uma_replica(self):
        """KAM-459, KAM-490, KAM-521: o `com`, o `proxy-tls` e o `onboarding-web` nao param, nem o `gwy-canais` (KAM-515) e o `litellm` (KAM-567)."""
        for amb in (STAGING, PROD):
            trocas = {}
            for caminho in sorted((RAIZ / amb.manifestos).glob("*.yaml")):
                for o in yaml_estrito.ler(caminho.read_text(encoding="utf-8")).get("items", []):
                    if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS and o["spec"]["replicas"] == 1:
                        trocas[o["metadata"]["name"]] = o["spec"]["strategy"]
            with self.subTest(amb.nome):
                for nome in ("com", "onboarding-web", "proxy-tls", "gwy-canais", "litellm"):
                    self.assertEqual(
                        trocas.pop(nome), {"rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}, "type": "RollingUpdate"}
                    )
                self.assertGreater(len(trocas), 5)
                self.assertEqual({t["type"] for t in trocas.values()}, {"Recreate"})

    def test_quem_liga_um_numero_tem_tempo_de_acabar(self):
        """KAM-515: o `code` da Meta so serve uma vez; aos 30 s do Kubernetes, uma ligacao a meio perdia-se."""
        prazos = {}
        for caminho in sorted((RAIZ / STAGING.manifestos).glob("*.yaml")):
            for o in yaml_estrito.ler(caminho.read_text(encoding="utf-8")).get("items", []):
                if o["kind"] == "Deployment" and "terminationGracePeriodSeconds" in o["spec"]["template"]["spec"]:
                    prazos[o["metadata"]["name"]] = o["spec"]["template"]["spec"]["terminationGracePeriodSeconds"]
        # KAM-567: o `litellm` espera 20 s antes de parar, e um pedido ao fornecedor leva ate 20 s, com uma repeticao.
        self.assertEqual(prazos, {"gwy-canais": 180, "litellm": 60})

    def test_a_entrada_nova_espera_pela_rede_e_a_antiga_pelo_traefik(self):
        """KAM-490: sem a primeira, o Pod novo fica pronto sem rede; sem a segunda, o antigo recusa o que o Traefik ainda manda."""
        for amb in (STAGING, PROD):
            objectos = yaml_estrito.ler((RAIZ / amb.manifestos / "proxy-tls.yaml").read_text(encoding="utf-8"))["items"]
            pod = next(o for o in objectos if o["kind"] == "Deployment")["spec"]["template"]["spec"]
            contentor = pod["containers"][0]
            with self.subTest(amb.nome):
                self.assertEqual(contentor["lifecycle"], {"preStop": {"sleep": {"seconds": 10}}})
                # A espera sai dos 30 s do Pod: tem de sobrar tempo para acabar os pedidos a meio.
                self.assertNotIn("terminationGracePeriodSeconds", pod)
                # Por extenso, e a mao: um `;` no lugar de um `&&`, ou um `|| true`, anulava a sonda.
                self.assertEqual(contentor["startupProbe"]["exec"]["command"], [
                    "/bin/sh", "-c", "wget -q -O /dev/null http://127.0.0.1:2019/config/ && nc -z 127.0.0.1 8443"
                    f" && nslookup proxy-tls.{amb.espaco}.svc.cluster.local >/dev/null",
                ])

    def test_gerar_escreve_e_apaga_o_que_sobra(self):
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            for c in ("infra", "services", "ci", "llm"):
                shutil.copytree(RAIZ / c, raiz / c, ignore=shutil.ignore_patterns(
                    "node_modules", "dist", "src", "tests", "__pycache__", "coverage", "x11", "release"))
            alvo = raiz / gerar.MANIFESTOS / "gwy.yaml"
            alvo.write_text("a: 1\n", encoding="utf-8")
            (raiz / gerar.MANIFESTOS / "a-mais.yaml").write_text("a: 1\n", encoding="utf-8")
            esperado = [f"{gerar.MANIFESTOS}/gwy.yaml", f"{gerar.MANIFESTOS}/a-mais.yaml"]
            self.assertEqual(gerar.gerar(raiz, escrever=False), esperado)
            self.assertEqual(correr("--root", pasta, "gerar", "--verificar")[0], 1)
            self.assertEqual(
                correr("--root", pasta, "check"), (2, "k3s_staging: a-mais.yaml: um objecto sem tipo ou sem nome\n")
            )
            self.assertEqual(correr("--root", pasta, "gerar")[0], 0)
            self.assertEqual(gerar.gerar(raiz, escrever=False), [])
            self.assertFalse((raiz / gerar.MANIFESTOS / "a-mais.yaml").exists())


if __name__ == "__main__":
    unittest.main()
