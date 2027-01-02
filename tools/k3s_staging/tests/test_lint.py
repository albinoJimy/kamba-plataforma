"""Os manifestos versionados contra o compose, e um canario por cada coisa conferida (KAM-272)."""

from __future__ import annotations

import copy
import dataclasses
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import fonte, gerar, lint, valores
from k3s_staging.ambiente import AMBIENTES, PROD as PRODUCAO, STAGING
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]
SERVICOS = fonte.ler(RAIZ)
OBJECTOS = lint.ler(RAIZ)
SAEM = gerar.com_saida(RAIZ)
FORA, POR_LIGAR = fonte.lista(RAIZ)
PROD = (RAIZ / fonte.PROD).read_text(encoding="utf-8")


#: KAM-421: cada uma tem de dar o achado `a sonda`.
MUTACOES_DA_SONDA = (
    lambda i, m, c: c["readinessProbe"].update(periodSeconds=10),
    lambda i, m, c: c["readinessProbe"].update(timeoutSeconds=5),
    lambda i, m, c: c["readinessProbe"].update(failureThreshold=99),
    lambda i, m, c: c["readinessProbe"].update(
        {"exec": {"command": ["true"]}} if "httpGet" in c["readinessProbe"]
        else {"httpGet": {"path": "/healthz", "port": 1}}
    ),
    lambda i, m, c: (
        c["readinessProbe"].pop("httpGet"), c["readinessProbe"].update(exec={"command": ["true"]})
    ) if "httpGet" in c["readinessProbe"] else c["readinessProbe"]["exec"].update(command=["true"]),
    lambda i, m, c: c["readinessProbe"]["httpGet"].update(port=1)
    if "httpGet" in c["readinessProbe"] else c["readinessProbe"].pop("exec"),
    lambda i, m, c: c["readinessProbe"]["httpGet"].update(path="/outro")
    if "httpGet" in c["readinessProbe"] else c["readinessProbe"].update(periodSeconds=30.5),
)


#: KAM-469: cada uma tem de dar o achado `a sonda de arranque`.
MUTACOES_DO_ARRANQUE = (
    lambda c: c.pop("startupProbe") if "startupProbe" in c else c.update(startupProbe={"exec": {"command": ["true"]}}),
    lambda c: c.setdefault("startupProbe", {}).update(failureThreshold=5),
    lambda c: c.setdefault("startupProbe", {}).update(periodSeconds=30),
    lambda c: c.setdefault("startupProbe", {}).update(httpGet={"path": "/outro", "port": 1}),
)


def mexido() -> tuple[lint.Objectos, dict[str, dict]]:
    objectos = copy.deepcopy(OBJECTOS)
    return objectos, lint.implantacoes(objectos)


class TestOTodo(unittest.TestCase):
    def test_os_versionados_estao_conformes(self):
        self.assertEqual(lint.varrer(RAIZ), [])

    def test_ha_o_que_conferir(self):
        """Um verde sobre nada nao prova nada."""
        # KAM-310: de 27 para 28, com o `privacidade`; KAM-333: 29, com o `worker-canal-hnd`; KAM-404: 30, com o `com-reembolsos`;
        # KAM-515: 31, com o `gwy-canais`; KAM-527: 32, com o `alertas-sms`.
        # KAM-531: 34, com o `conversor` e o `antivirus`.
        # KAM-653: 35, com a `gestao`; KAM-654: 36, com o `gestao-porteiro`.
        self.assertEqual(len(SERVICOS), 36)
        self.assertEqual(set(lint.implantacoes(OBJECTOS)), set(SERVICOS) | {gerar.DNS})
        self.assertEqual(
            SAEM & set(SERVICOS),
            {"gwy", "gwy-canais", "agr", "litellm", "onboarding-lote", "onboarding-web", "worker-canal-entrada", "worker-canal-consumidor", "worker-canal-hnd", "pay",
             "antivirus",  # KAM-531: so as assinaturas
             # KAM-522: a sonda da entrada publica.
             "prometheus",
             # KAM-527: os alertas graves por SMS.
             "alertas-sms"},
        )


class TestListas(unittest.TestCase):
    NOMES = fonte.nomes(RAIZ)

    def listas(self, objectos=OBJECTOS, nomes=None, fora=FORA, por_ligar=POR_LIGAR):
        return lint.listas(objectos, self.NOMES if nomes is None else nomes, fora, por_ligar)

    def test_canario_um_servico_de_um_lado_so(self):
        for nome in sorted(SERVICOS):
            sem = {f: o for f, o in OBJECTOS.items() if f != f"{nome}.yaml"}
            achados = self.listas(sem, por_ligar={})
            self.assertEqual(achados, [f"{nome}: no compose, sem manifesto e fora da lista"])
            achados = self.listas(nomes=self.NOMES - {nome})
            self.assertEqual(achados, [f"{nome}: com manifesto, e o compose nao o tem"])

    def test_canario_da_lista(self):
        novo = self.NOMES | {"novo"}
        self.assertEqual(self.listas(nomes=novo), ["novo: no compose, sem manifesto e fora da lista"])
        self.assertEqual(self.listas(fora={}), ["langfuse: no compose, sem manifesto e fora da lista"])
        razao = "uma razao que chega para o ensaio"
        self.assertEqual(self.listas(fora=FORA | {"gwy": razao}), ["gwy: na lista `fora`, e tem manifesto"])
        self.assertEqual(self.listas(fora=FORA | {"x": razao}), ["x: na lista `fora`, e o compose nao o tem"])
        self.assertEqual(self.listas(por_ligar={"langfuse": razao}), ["langfuse: na lista `por_ligar`, e nao corre"])
        self.assertEqual(self.listas(por_ligar={"gwy": " "}), ["gwy: sem razao"])


class TestPropriedades(unittest.TestCase):
    def exige(self, objectos: lint.Objectos, achado: str) -> None:
        self.assertIn(achado, lint.propriedades(objectos, SERVICOS))

    def test_canario_de_cada_propriedade_em_cada_manifesto(self):
        """Tira-se uma de cada vez, servico a servico, e exige-se o achado pelo nome."""
        def contexto(c, chave, valor=None):
            c["securityContext"].pop(chave) if valor is None else c["securityContext"].update({chave: valor})

        mutacoes = {
            "falta so de leitura": lambda c, p: contexto(c, "readOnlyRootFilesystem"),
            "falta sem novos privilegios": lambda c, p: contexto(c, "allowPrivilegeEscalation", True),
            "falta capacidades retiradas": lambda c, p: contexto(c, "capabilities"),
            "falta sem root": lambda c, p: contexto(c, "runAsUser", 0),
            "falta seccomp": lambda c, p: contexto(c, "seccompProfile"),
            "falta sem contexto a mais": lambda c, p: contexto(c, "privileged", True),
            "falta memoria pedida e metade do limite": lambda c, p: c["resources"]["limits"].pop("memory"),
            "falta memoria pedida e metade do limite ": lambda c, p: c["resources"]["requests"].update(
                memory=c["resources"]["limits"]["memory"]
            ),
            "falta limite de cpu": lambda c, p: c["resources"]["limits"].pop("cpu"),
            "falta prazo": lambda c, p: None,
            "falta sonda": lambda c, p: c.pop("readinessProbe"),
            "falta sem ligacoes por ambiente": lambda c, p: p.pop("enableServiceLinks"),
            "falta sem porta do no": lambda c, p: c.update(ports=[{"containerPort": 1, "hostPort": 1}]),
            "falta sem $( no comando": lambda c, p: c.update(args=["$(X)"]),
            "mais do que um contentor": lambda c, p: p["containers"].append({}),
            "chave do Pod por conferir: hostNetwork": lambda c, p: p.update(hostNetwork=True),
            "chave do contentor por conferir: lifecycle": lambda c, p: c.update(lifecycle={}),
            "volume x de tipo ['hostPath']": lambda c, p: p["volumes"].append({"name": "x", "hostPath": {}}),
            "a credencial do cluster nao esta como devia": lambda c, p: p.pop("automountServiceAccountToken"),
            "falta sem contentor de entrada a mais": lambda c, p: p.update(
                initContainers=[*p.get("initContainers", []), {"name": "outra"}]
            ),
        }
        for nome in lint.implantacoes(OBJECTOS):
            for achado, mudar in mutacoes.items():
                objectos, por_nome = mexido()
                pod = por_nome[nome]["spec"]["template"]["spec"]
                mudar(pod["containers"][0], pod)
                if achado == "falta prazo":
                    del por_nome[nome]["spec"]["progressDeadlineSeconds"]
                with self.subTest(nome, achado=achado):
                    self.exige(objectos, f"{nome}: {achado.strip()}")

    def test_canario_do_que_o_compose_diz(self):
        mutacoes = {
            "a imagem": lambda i, m, c: c.update(image="outra@sha256:" + "0" * 64),
            "o utilizador": lambda i, m, c: c["securityContext"].update(runAsGroup=4242),
            "as capacidades dadas": lambda i, m, c: c["securityContext"]["capabilities"].update(add=["SYS_ADMIN"]),
            "a memoria": lambda i, m, c: c["resources"]["limits"].update(memory="9Gi"),
            "o cpu": lambda i, m, c: c["resources"]["limits"].update(cpu="64"),
            "as replicas": lambda i, m, c: i["spec"].update(replicas=7),
            "a troca": lambda i, m, c: i["spec"].update(strategy={"type": "OnDelete"}),
            "o prazo de saida": lambda i, m, c: m["spec"].update(terminationGracePeriodSeconds=7),
            "o ambiente": lambda i, m, c: c.update(env=[{"name": "X", "value": "y"}]),
            "a entrada": lambda i, m, c: c.update(command=["/bin/false"]),
            "o comando": lambda i, m, c: c.update(args=["outro"]),
            "as redes": lambda i, m, c: m["metadata"]["labels"].update({f"{gerar.REDE}outra": "sim"}),
            "a resolucao de nomes": lambda i, m, c: m["spec"].update(dnsPolicy="ClusterFirst"),
            "a espera pela base": lambda i, m, c: m["spec"].update(
                volumes=[v for v in m["spec"]["volumes"] if v["name"] != gerar.GATILHO]
                if any(v["name"] == gerar.GATILHO for v in m["spec"]["volumes"])
                else [*m["spec"]["volumes"], {"name": gerar.GATILHO, "configMap": {"name": gerar.MARCA}}]
            ),
            "a espera pela rede": lambda i, m, c: m["spec"].pop("initContainers")
            if "initContainers" in m["spec"] else m["spec"].update(initContainers=[gerar.contentor_de_espera()]),
            "os ficheiros": lambda i, m, c: (
                m["spec"]["volumes"].append({"name": "x", "configMap": {"name": "x"}}),
                c["volumeMounts"].append({"name": "x", "mountPath": "/x"}),
            ),
            "os volumes": lambda i, m, c: (
                m["spec"]["volumes"].append({"name": "x", "persistentVolumeClaim": {"claimName": "x"}}),
                c["volumeMounts"].append({"name": "x", "mountPath": "/x"}),
            ),
            "o contexto do Pod": lambda i, m, c: m["spec"]["securityContext"].update(supplementalGroups=[0]),
            "a sonda": lambda i, m, c: c.update(readinessProbe={}),
            # KAM-490: quem tem a espera a saida perde-a, e quem nao a tem ganha-a.
            "a saida": lambda i, m, c: c.pop("lifecycle") if "lifecycle" in c else c.update(
                lifecycle=gerar.saida_de(gerar.BORDA_SERVICO)
            ),
            "uma montagem por volume": lambda i, m, c: m["spec"]["volumes"].append({"name": "x", "configMap": {}}),
            "um ficheiro so": lambda i, m, c: (
                m["spec"]["volumes"].append({"name": "x", "configMap": {"name": "x"}}),
                c["volumeMounts"].append({"name": "x", "mountPath": "/x", "subPath": "y"}),
            ),
            "os pedidos de volume": lambda i, m, c: (
                m["spec"]["volumes"].append({"name": "x", "persistentVolumeClaim": {"claimName": "y"}}),
                c["volumeMounts"].append({"name": "x", "mountPath": "/x"}),
            ),
            "as pastas em memoria": lambda i, m, c: (
                m["spec"]["volumes"].append({"name": "x", "emptyDir": {}}),
                c["volumeMounts"].append({"name": "x", "mountPath": "/x"}),
            ),
        }
        for nome, servico in SERVICOS.items():
            for o_que, mudar in mutacoes.items():
                objectos, por_nome = mexido()
                implantacao = por_nome[nome]
                modelo = implantacao["spec"]["template"]
                mudar(implantacao, modelo, modelo["spec"]["containers"][0])
                with self.subTest(nome, o_que=o_que):
                    self.exige(objectos, f"{nome}: nao e como no compose: {o_que}")
            # KAM-459, KAM-490: a volta ao `Recreate` recusa-se em quem se sobrepoe, e so nesses.
            objectos, por_nome = mexido()
            por_nome[nome]["spec"]["strategy"] = {"type": "Recreate"}
            with self.subTest(nome, troca="Recreate"):
                (self.assertNotIn if servico.replicas == 1 and nome not in gerar.SOBREPOEM else self.assertIn)(
                    f"{nome}: nao e como no compose: a troca", lint.propriedades(objectos, SERVICOS)
                )
            # A marca por montar nao trava o Pod: o kubelet ignora um volume que ninguem usa.
            for volume, o_que in ((gerar.GATILHO, "a espera pela base"), ("segredos", "a montagem dos segredos")):
                objectos, por_nome = mexido()
                contentor = por_nome[nome]["spec"]["template"]["spec"]["containers"][0]
                antes = len(contentor["volumeMounts"])
                contentor["volumeMounts"] = [m for m in contentor["volumeMounts"] if m["name"] != volume]
                if len(contentor["volumeMounts"]) < antes:
                    self.exige(objectos, f"{nome}: nao e como no compose: {o_que}")
            # KAM-421: os tempos do fundador, o GET certo, e o `exec` recusado onde o GET cabe.
            for indice, mudar in enumerate(MUTACOES_DA_SONDA):
                objectos, por_nome = mexido()
                mudar(None, None, por_nome[nome]["spec"]["template"]["spec"]["containers"][0])
                with self.subTest(nome, sonda=indice):
                    self.exige(objectos, f"{nome}: nao e como no compose: a sonda")
            for indice, mudar in enumerate(MUTACOES_DO_ARRANQUE):
                objectos, por_nome = mexido()
                mudar(por_nome[nome]["spec"]["template"]["spec"]["containers"][0])
                with self.subTest(nome, arranque=indice):
                    self.exige(objectos, f"{nome}: nao e como no compose: a sonda de arranque")
            if servico.com_lancador:
                self._canarios_do_segredo(nome)

    def _canarios_do_segredo(self, nome: str) -> None:
        """O molde, o Secret dos valores com as chaves que o molde le e mais nenhuma, e o lancador."""
        def fontes(por_nome):
            volumes = por_nome[nome]["spec"]["template"]["spec"]["volumes"]
            return next(v for v in volumes if v["name"] == "segredos")["projected"]["sources"]

        def itens(f):
            return next(x["secret"]["items"] for x in f if "secret" in x)

        def molde(objectos):
            return next(o for o in objectos[f"{nome}.yaml"] if o["kind"] == "ConfigMap")["data"]

        mutacoes = {
            "outro molde": lambda o, f: f[0]["configMap"].update(name="outro-segredos"),
            "sem lancador": lambda o, f: f.pop(),
            "outro Secret": lambda o, f: next(x for x in f if "secret" in x)["secret"].update(name="outro"),
            "uma chave a mais": lambda o, f: itens(f).append({"key": "X", "path": "valores/X"}),
            "uma chave a menos": lambda o, f: itens(f).pop(),
            "outro caminho": lambda o, f: itens(f)[0].update(path="outro/" + itens(f)[0]["key"]),
            "o molde le outra": lambda o, f: molde(o).update(
                {"segredos.env": molde(o)["segredos.env"] + "IFS= read -r Y < /run/kamba/valores/Y || :\n"}
            ),
            "sem o molde": lambda o, f: o[f"{nome}.yaml"].remove(
                next(x for x in o[f"{nome}.yaml"] if x["kind"] == "ConfigMap")
            ),
        }
        if not any("secret" in f for f in fontes(mexido()[1])):
            # Sem chaves nao ha Secret (KAM-446: o `registo-pg` so lia o commit): dar-lho e que e a mutacao.
            mutacoes = {k: mutacoes[k] for k in ("outro molde", "sem lancador", "o molde le outra", "sem o molde")} | {
                "um Secret a mais": lambda o, f: f.append({"secret": {"name": "outro", "items": [{"key": "X", "path": "valores/X"}]}}),
            }
        for o_que, mudar in mutacoes.items():
            objectos, por_nome = mexido()
            mudar(objectos, fontes(por_nome))
            with self.subTest(nome, segredo=o_que):
                self.exige(objectos, f"{nome}: nao e como no compose: o segredo por ficheiro")

    def test_canario_de_um_compose_menos_endurecido(self):
        import dataclasses

        for mudanca in ({"so_de_leitura": False}, {"sem_novos_privilegios": False}, {"retira": ()}):
            frouxo = SERVICOS | {"gwy": dataclasses.replace(SERVICOS["gwy"], **mudanca)}
            self.assertEqual(
                lint.propriedades(OBJECTOS, frouxo), ["gwy: nao e como no compose: o compose endurece-o"]
            )

    def test_canario_do_resto_do_espaco(self):
        objectos, _ = mexido()
        objectos["00-espaco.yaml"][0]["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] = "baseline"
        self.exige(objectos, "o espaco nao exige o perfil `restricted`")
        objectos, _ = mexido()
        next(lint.do_tipo(objectos, "ClusterRole"))["rules"][0]["resources"].append("secrets")
        self.exige(objectos, "kamba-staging-dns: um papel que faz mais do que ler nomes")
        objectos, _ = mexido()
        next(o for o in lint.do_tipo(objectos, "Service") if o["metadata"]["name"] == "gwy")["spec"]["type"] = "NodePort"
        self.exige(objectos, "gwy: um nome com mais do que nome")
        for tipo in ("DaemonSet", "Pod", "Job", "Secret"):
            objectos, _ = mexido()
            objectos["gwy.yaml"].append({"kind": tipo})
            self.exige(objectos, f"tipo por conferir: {tipo}")
        objectos, por_nome = mexido()
        por_nome["postgres"]["spec"]["template"]["spec"]["containers"][0]["image"] = "pgvector/pgvector:0.8.7-pg18"
        self.exige(objectos, "postgres: imagem sem digest")

    def test_nenhum_valor_do_deploy_esta_no_manifesto(self):
        """Um `${...}` do compose nunca chega ao `env:`: vai no ficheiro do Secret."""
        for nome, implantacao in lint.implantacoes(OBJECTOS).items():
            contentor = implantacao["spec"]["template"]["spec"]["containers"][0]
            for variavel in contentor.get("env", []):
                self.assertNotIn("SECRET", variavel["name"], nome)
                self.assertNotIn("${", variavel["value"], nome)
                self.assertNotIn("valueFrom", variavel, nome)


class TestRedes(unittest.TestCase):
    def redes(self, objectos):
        return lint.redes(objectos, SERVICOS, SAEM)

    def test_o_avaliador_distingue(self):
        caminhos = lint.caminhos(OBJECTOS)
        tem = lambda a, b, p: (a, b, p, "TCP") in caminhos  # noqa: E731
        self.assertTrue(tem("com", "postgres", lint.QUALQUER))
        self.assertFalse(tem("proxy-tls", "postgres", lint.QUALQUER))
        self.assertTrue(tem("gwy", "proxy-saida", 3128))
        for sem_destinos in ("com", "chatwoot", "idx", "alertmanager"):
            self.assertFalse(tem(sem_destinos, "proxy-saida", 3128), sem_destinos)
        self.assertEqual({a for a, b, p, _ in caminhos if b == "mundo"}, {"proxy-saida"})
        # KAM-522: a unica volta para dentro e a nossa entrada publica, e so por ele.
        self.assertEqual({(a, p) for a, b, p, _ in caminhos if b == "traefik" and p != 53}, {("proxy-saida", 8443)})
        self.assertEqual({b for a, b, _, _ in caminhos if a == "traefik"}, {"proxy-tls"})
        self.assertEqual({b for a, b, _, _ in caminhos if a in ("mundo", "kube-system", "default")}, set())
        self.assertEqual({b for a, b, _, _ in caminhos if a == lint.IMPREVISTO}, {gerar.DNS})
        self.assertNotIn("proxy-saida", {b for a, b, _, _ in caminhos if a in lint.PASSOS})

    def test_canario_um_caminho_a_mais(self):
        politica = lambda quem, **regras: {  # noqa: E731
            "kind": "NetworkPolicy",
            "spec": {"podSelector": quem, "policyTypes": [k.title() for k in regras], **regras},
        }
        aqui = lambda n: {"matchLabels": {gerar.NOME: n}}  # noqa: E731
        casos = {
            "aberto a mais: idx -> proxy-saida:3128/TCP": [
                politica(aqui("idx"), egress=[{"to": [{"podSelector": aqui("proxy-saida")}]}]),
                politica(aqui("proxy-saida"), ingress=[{"from": [{"podSelector": aqui("idx")}]}]),
            ],
            "aberto a mais: idx -> mundo:443/TCP": [
                politica(aqui("idx"), egress=[{"ports": [{"port": 443, "protocol": "TCP"}]}]),
            ],
            "aberto a mais: kube-system -> com:4321/TCP": [
                politica(aqui("com"), ingress=[{"from": [{"namespaceSelector": {}}]}]),
            ],
            "aberto a mais: default -> postgres:4321/SCTP": [
                politica(aqui("postgres"), ingress=[{"from": [{"namespaceSelector": {
                    "matchLabels": {"kubernetes.io/metadata.name": "default"}}}]}]),
            ],
            "aberto a mais: default -> postgres:5432/TCP": [
                politica(aqui("postgres"), ingress=[{
                    "from": [{"namespaceSelector": {}}], "ports": [{"port": 5432, "protocol": "TCP"}]}]),
            ],
            "aberto a mais: idx -> mundo:80/TCP": [
                politica(aqui("idx"), egress=[{"ports": [{"port": 80, "protocol": "TCP"}]}]),
            ],
            "aberto a mais: imprevisto -> mundo:8080/TCP": [
                politica({}, egress=[{"ports": [{"port": 8080, "protocol": "TCP"}]}]),
            ],
            "aberto a mais: passo na base -> mundo:4321/TCP": [politica(aqui("passo-1"), egress=[{}])],
            "aberto a mais: dns -> mundo:6443/TCP": [
                politica(aqui("dns"), egress=[{"ports": [{"port": 6443, "protocol": "TCP"}]}]),
            ],
            "aberto a mais: proxy-tls -> postgres:4321/TCP": [
                politica(aqui("proxy-tls"), egress=[{"to": [{"podSelector": {}}]}]),
                politica(aqui("postgres"), ingress=[{}]),
            ],
        }
        for achado, politicas in casos.items():
            objectos, _ = mexido()
            objectos["10-rede.yaml"] += politicas
            with self.subTest(achado):
                self.assertIn(achado, self.redes(objectos))

    def test_canario_cada_politica_faz_falta(self):
        """Tirar uma qualquer das versionadas muda quem fala com quem."""
        for indice, politica in enumerate(OBJECTOS["10-rede.yaml"]):
            objectos, _ = mexido()
            del objectos["10-rede.yaml"][indice]
            with self.subTest(politica["metadata"]["name"]):
                self.assertNotEqual(self.redes(objectos), [])

    def test_canario_o_proxy_para_dentro(self):
        """Uma rede privada a menos nas excepcoes, seja qual for, e o bloco deixa de se ler."""
        self.assertEqual(gerar.PRIVADAS, (
            "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
        ))
        for rede in gerar.PRIVADAS:
            objectos, _ = mexido()
            proxy = next(p for p in objectos["10-rede.yaml"] if p["metadata"]["name"] == "proxy-sai")
            proxy["spec"]["egress"][0]["to"][0]["ipBlock"]["except"].remove(rede)
            with self.subTest(rede), self.assertRaises(lint.FormaDesconhecida):
                self.redes(objectos)

    def test_canario_um_servico_numa_rede_a_mais(self):
        objectos, por_nome = mexido()
        por_nome["prometheus"]["spec"]["template"]["metadata"]["labels"][f"{gerar.REDE}data"] = "sim"
        self.assertIn("aberto a mais: prometheus -> postgres:4321/TCP", self.redes(objectos))

    def test_uma_forma_por_conhecer_levanta(self):
        for regra in (
            {"to": [{"outro": {}}]}, {"para": []}, {"ports": [{"port": 1, "protocol": "TCP", "endPort": 9}]},
            {"to": [{"podSelector": {"matchExpressions": [{"key": "x", "operator": "In", "values": []}]}}]},
            {"to": [{"podSelector": {"outro": {}}}]}, {"to": [{}]},
            {"ports": [{"port": "postgres", "protocol": "TCP"}]}, {"ports": [{"protocol": "TCP"}]},
            {"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]},
        ):
            objectos, _ = mexido()
            objectos["10-rede.yaml"].append(
                {"kind": "NetworkPolicy", "spec": {"podSelector": {}, "policyTypes": ["Egress"], "egress": [regra]}}
            )
            with self.subTest(regra), self.assertRaises(lint.FormaDesconhecida):
                self.redes(objectos)


class TestSaidas(unittest.TestCase):
    def saidas(self, mudar=lambda d: None):
        dados = load_file(RAIZ / gerar.SAIDAS)
        mudar(dados)
        return lint.saidas(RAIZ, SERVICOS, dados)

    @staticmethod
    def do_correio(dados):
        return next(d for d in dados["destinos"] if d["fqdn"] == "smtp.gmail.com")

    def test_canarios(self):
        destino = {"fqdn": "exemplo.ao", "porta": 443, "protocolo": "https"}
        casos = (
            (lambda d: d.update(por_omissao="abrir"), "a lista de saidas nao nega por omissao"),
            (lambda d: d["destinos"].append(destino), "exemplo.ao: aberto, e nenhum servico o declara"),
            (lambda d: d["sem_destino"].append({"fqdn": "a.ao", "razao": "x" * 30}), "a.ao: fechado, e nenhum servico o declara"),
            (lambda d: d["destinos"].pop(), "entrada.invalid: declarado, sem destino e sem razao"),
            (lambda d: d["sem_destino"].pop(), "generativelanguage.googleapis.com: declarado, sem destino e sem razao"),
            (lambda d: d["destinos"].append(destino | {"fqdn": "api.openai.com"}), "api.openai.com: aberto e fechado ao mesmo tempo"),
            (lambda d: d["sem_destino"][0].update(razao=""), "api.openai.com: sem razao"),
            (lambda d: d["destinos"][0].update(porta=80), "graph.facebook.com: so a 443, e por https"),
            (lambda d: d["destinos"][0].update(porta=465, protocolo="smtps"), "graph.facebook.com: so a 443, e por https"),
            (lambda d: self.do_correio(d).update(porta=587), "smtp.gmail.com: so a 443, e por https"),
            (lambda d: self.do_correio(d).update(protocolo="smtp"), "smtp.gmail.com: so a 443, e por https"),
            (lambda d: d["destinos"][0].update(fqdn="*"), "*: nao e um nome"),
            (lambda d: d["destinos"][0].update(fqdn="192.0.2.1"), "192.0.2.1: nao e um nome"),
        )
        self.assertEqual(self.saidas(), [])
        for mudar, achado in casos:
            with self.subTest(achado):
                self.assertIn(achado, self.saidas(mudar))

    def test_o_envoy_abre_so_a_lista_deste_ambiente(self):
        texto = (RAIZ / gerar.ENVOY).read_text(encoding="utf-8")
        permitidos = texto.partition("name: permitidos")[2].partition("routes:")[0]
        self.assertEqual(
            sorted(x.strip(' -"') for x in permitidos.splitlines() if x.strip().startswith('- "')),
            [
                "api.anthropic.com", "api.anthropic.com:443",
                "api.doppler.com", "api.doppler.com:443",
                "api.sandbox.proxypay.co.ao", "api.sandbox.proxypay.co.ao:443",
                "database.clamav.net", "database.clamav.net:443",  # KAM-531: as assinaturas do antivirus
                "graph.facebook.com", "graph.facebook.com:443",
                "lookaside.fbsbx.com", "lookaside.fbsbx.com:443",
                "smsapi.sudomakes.com", "smsapi.sudomakes.com:443",  # o fornecedor de SMS: muda com ele (KAM-609)
                "smtp.gmail.com", "smtp.gmail.com:465",  # KAM-580: o codigo de entrada por email
            ],
        )
        montado = lint.implantacoes(OBJECTOS)["proxy-saida"]["spec"]["template"]["spec"]["volumes"]
        self.assertIn({"key": "0-envoy.yaml", "path": "envoy.yaml"}, [i for v in montado for i in v.get("configMap", {}).get("items", [])])
        self.assertEqual(gerar.ficheiros_de(RAIZ, SERVICOS["proxy-saida"])[0][1], {"0-envoy.yaml": gerar.ENVOY})


class TestFlags(unittest.TestCase):
    """KAM-507: uma flag ligada sem a ligacao passou as medicoes, e falhou no primeiro telefone."""

    PAINEL = "KAMBA_CONFIRMAR_NO_PAINEL"
    DO_PAINEL = "KAMBA_SECRET_AGR_PAINEL_TOKEN"
    MEDIA = "lookaside.fbsbx.com"
    ASSINATURAS = "database.clamav.net"
    CORREIO = "smtp.gmail.com"
    DOCUMENTOS = "KAMBA_DOCUMENTOS_DA_LOJA"
    CLASSES = {
        amb.nome: valores.Classificacao(RAIZ, fonte.ler(RAIZ, amb), valores.Configuracao(RAIZ, amb=amb))
        for amb in (STAGING, PRODUCAO)
    }

    def flags(self, *mudancas, abertos=(MEDIA, ASSINATURAS, CORREIO), amb=STAGING):
        """Cada mudanca e `(servico, variavel, valor)`: `None` tira-a, e um `${...}` interpola-a."""
        servicos = copy.deepcopy(fonte.ler(RAIZ, amb))
        for nome, chave, valor in mudancas:
            s = servicos[nome]
            literais = {k: v for k, v in s.literais.items() if k != chave}
            do_deploy = {k: v for k, v in s.do_deploy.items() if k != chave}
            if valor is not None:
                (do_deploy if "${" in valor else literais)[chave] = valor
            servicos[nome] = dataclasses.replace(s, literais=literais, do_deploy=do_deploy)
        return lint.flags(RAIZ, servicos, self.CLASSES[amb.nome], set(abertos))

    def test_canarios(self):
        web, agr, url = "onboarding-web", "agr", "KAMBA_AGR_URL"
        casos = (
            # O defeito de 2026-12-26, tal como estava.
            ([(web, url, "${ONBOARDING_AGR_URL:-}")], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `{url}`"),
            ([(web, url, "")], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `{url}`"),
            ([(web, url, None)], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `{url}`"),
            ([(web, self.DO_PAINEL, None)], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `{self.DO_PAINEL}`"),
            ([(agr, self.DO_PAINEL, None)], f"{self.PAINEL}: ligada, e `{agr}` pode ficar sem `{self.DO_PAINEL}`"),
            ([(web, "ONBOARDING_APP_DB_URL", None)], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `ONBOARDING_APP_DB_URL`"),
            ([(web, "ONBOARDING_COM_INTERNO_URL", None)], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `ONBOARDING_COM_INTERNO_URL`"),
            ([(agr, self.PAINEL, "desligada")], f"{self.PAINEL}: ligada, e `{agr}` nao liga a `{self.PAINEL}`"),
            ([(web, self.PAINEL, "desligada")], f"{self.PAINEL}: ligada, e `{web}` nao liga a `{self.PAINEL}`"),
            (
                [(web, self.PAINEL, None), (agr, self.PAINEL, None)],
                f"KAMBA_COMPROVATIVO_DE_TRANSFERENCIA: ligada, e `{web}` nao liga a `{self.PAINEL}`",
            ),
        )
        # A outra metade do mesmo defeito: a pagina abria, e nao mostrava o ficheiro.
        ficheiro = "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA"
        casos += tuple(
            ([(servico, chave, None)], f"{ficheiro}: ligada, e `{servico}` pode ficar sem `{chave}`")
            for servico, chave in (
                (web, "ONBOARDING_LOTE_INTERNO_URL"), (web, "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"),
                (web, "ONBOARDING_APP_DB_URL"), (web, "ONBOARDING_IDENTITY_DB_URL"),
                ("onboarding-lote", "LOTE_INTERNO_PORT"), ("onboarding-lote", "LOTE_INTERNO_HOST"),
                ("onboarding-lote", "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"), ("onboarding-lote", "ONBOARDING_ORIGEM"),
            )
        ) + tuple(
            ([(servico, ficheiro, None)], f"{ficheiro}: ligada, e `{servico}` nao liga a `{ficheiro}`")
            for servico in (agr, web, "worker-canal-entrada", "onboarding-lote")
        ) + (
            ([(agr, self.PAINEL, "1")], f"{self.PAINEL}: ligada, e `{agr}` nao liga a `{self.PAINEL}`"),
            ([(web, "ONBOARDING_IDENTITY_DB_URL", None)], f"COM_SEGUNDA_PESSOA: ligada, e `{web}` pode ficar sem `ONBOARDING_IDENTITY_DB_URL`"),
            ([(web, url, " ")], f"{self.PAINEL}: ligada, e `{web}` pode ficar sem `{url}`"),
        )
        contratos = "KAMBA_CONTRATOS_DA_LOJA"  # KAM-444
        casos += (
            ([(web, self.DOCUMENTOS, None)], f"{contratos}: ligada, e `{web}` nao liga a `{self.DOCUMENTOS}`"),
            ([(web, "ONBOARDING_APP_DB_URL", None)], f"{contratos}: ligada, e `{web}` pode ficar sem `ONBOARDING_APP_DB_URL`"),
        )
        assistente = "KAMBA_ASSISTENTE_NO_PAINEL"  # KAM-526
        casos += tuple(
            ([(servico, assistente, valor)], f"{assistente}: ligada, e `{servico}` nao liga a `{assistente}`")
            for servico in (agr, web) for valor in (None, "1")
        ) + (([(web, url, None)], f"{assistente}: ligada, e `{web}` pode ficar sem `{url}`"),)
        self.assertEqual(self.flags(), [])
        self.assertEqual(self.flags((web, url, "${ONBOARDING_AGR_URL:-http://agr:8000}")), [])
        for mudancas, achado in casos:
            with self.subTest(mudancas=mudancas):
                self.assertIn(achado, self.flags(*mudancas))

    def test_a_flag_da_imagem_pede_a_saida_da_media(self):
        """KAM-384: a saida da media estava fechada."""
        self.assertEqual(
            self.flags(abertos=(self.ASSINATURAS, self.CORREIO)),
            [
                f"{flag}: ligada, e a saida para {self.MEDIA} esta fechada"
                for flag in ("KAMBA_COMPROVATIVO_DE_TRANSFERENCIA", "KAMBA_IMAGEM_DO_CLIENTE")
            ],
        )

    def test_em_producao_a_flag_ligada_sozinha_e_recusada(self):
        self.assertEqual(self.flags(abertos=(), amb=PRODUCAO), [])
        self.assertEqual(
            self.flags(("onboarding-web", "KAMBA_CODIGO_POR_EMAIL", "ligada"), abertos=(self.MEDIA, self.ASSINATURAS)),
            [f"KAMBA_CODIGO_POR_EMAIL: ligada, e a saida para {self.CORREIO} esta fechada"],
        )
        for ligada in ("ligada", "${KAMBA_CONFIRMAR_NO_PAINEL:-}"):
            with self.subTest(ligada):
                self.assertIn(
                    f"{self.PAINEL}: ligada, e `onboarding-web` pode ficar sem `KAMBA_AGR_URL`",
                    self.flags(("agr", self.PAINEL, ligada), amb=PRODUCAO),
                )

    def test_os_documentos_da_loja_pedem_quem_os_abre_e_em_producao_o_parecer(self):
        """KAM-531."""
        lote, d = "onboarding-lote", self.DOCUMENTOS
        for mudanca, achado in (
            ((lote, "KAMBA_CONVERSOR_URL", None), f"{d}: ligada, e `{lote}` pode ficar sem `KAMBA_CONVERSOR_URL`"),
            ((lote, "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA", None), f"{d}: ligada, e `{lote}` pode ficar sem `KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA`"),
            ((lote, d, None), f"{d}: ligada, e `{lote}` nao liga a `{d}`"),
            (("onboarding-web", d, None), f"{d}: ligada, e `onboarding-web` nao liga a `{d}`"),
        ):
            with self.subTest(mudanca):
                self.assertIn(achado, self.flags(mudanca))
        self.assertIn(f"{d}: ligada, e a saida para {self.ASSINATURAS} esta fechada", self.flags(abertos=(self.MEDIA,)))
        em_prod = self.flags((lote, d, "ligada"), amb=PRODUCAO)
        for falta in ("KAMBA_DOCUMENTOS_PARECER", "KAMBA_DOCUMENTOS_DIAS_DE_GUARDA"):
            self.assertIn(f"{d}: ligada em prod, e `{lote}` pode ficar sem `{falta}`", em_prod)
        self.assertIn(f"{d}: ligada, e falta o servico `conversor`", em_prod)

    def test_o_check_corre_a_regra_nos_dois_ambientes(self):
        with mock.patch.object(lint, "flags", return_value=["canario"]):
            for amb in AMBIENTES:
                with self.subTest(amb.nome):
                    self.assertIn("canario", lint.varrer_ambiente(RAIZ, amb))


class TestAPortaDaInternet(unittest.TestCase):
    """KAM-581: o Traefik so le os Secrets do espaco da entrada."""

    def setUp(self) -> None:
        self.objectos = lint.instalados(RAIZ)

    def do(self, tipo: str, nome: str) -> dict:
        return next(o for lista in self.objectos.values() for o in lista if o["kind"] == tipo and o["metadata"]["name"] == nome)

    def achados(self) -> str:
        return "\n".join(lint.porta_da_internet(self.objectos))

    def test_os_versionados_passam(self) -> None:
        self.assertEqual(self.achados(), "")

    def test_o_manifesto_de_antes_e_recusado(self) -> None:
        for tipo in ("Role", "RoleBinding"):
            self.do(tipo, "kamba-traefik")["metadata"]["namespace"] = "kamba-@AMBIENTE@"
        self.assertIn("tem um papel em `kamba-@AMBIENTE@`", self.achados())

    def test_os_secrets_em_todo_o_cluster(self) -> None:
        papel = self.do("ClusterRole", "kamba-traefik")
        for recursos in (["secrets"], ["*"]):
            papel["rules"].append({"apiGroups": [""], "resources": recursos, "verbs": ["get"]})
            self.assertIn(f"le `{recursos[0]}` em todo o cluster", self.achados())
            papel["rules"].pop()

    def test_uma_ligacao_com_outro_nome_ou_por_um_grupo(self) -> None:
        self.objectos["registo.yaml"].append({
            "kind": "Role", "metadata": {"name": "outro", "namespace": "kamba-@AMBIENTE@"},
            "rules": [{"resources": ["secrets"], "verbs": ["get"]}],
        })
        ligacao = {"kind": "RoleBinding", "metadata": {"name": "outra", "namespace": "kamba-@AMBIENTE@"},
                   "roleRef": {"kind": "Role", "name": "outro"}}
        self.objectos["registo.yaml"].append(ligacao)
        for sujeito in (
            {"kind": "ServiceAccount", "name": "traefik", "namespace": "kube-system"},
            {"kind": "User", "name": "system:serviceaccount:kube-system:traefik"},
            {"kind": "Group", "name": "system:serviceaccounts"}, {"kind": "Group", "name": "system:authenticated"},
        ):
            with self.subTest(sujeito=sujeito):
                ligacao["subjects"] = [sujeito]
                self.assertIn("tem um papel em `kamba-@AMBIENTE@`", self.achados())
        ligacao["subjects"] = [{"kind": "ServiceAccount", "name": "traefik", "namespace": "outro"}]
        self.assertEqual(self.achados(), "")

    def test_um_papel_que_nao_se_conhece(self) -> None:
        self.do("ClusterRoleBinding", "kamba-traefik")["roleRef"]["name"] = "cluster-admin"
        self.assertIn("`cluster-admin`, que nao esta aqui", self.achados())

    def test_o_traefik_a_olhar_para_mais_espacos(self) -> None:
        argumentos = self.do("Deployment", "traefik")["spec"]["template"]["spec"]["containers"][0]["args"]
        onde = next(i for i, a in enumerate(argumentos) if "ingress.namespaces" in a)
        argumentos[onde] += ",kamba-@AMBIENTE@"
        self.assertIn("olha para", self.achados())
        del argumentos[onde]
        self.assertIn("todos os espacos", self.achados())

    def test_cada_entrada_so_com_o_que_lhe_cabe(self) -> None:
        """KAM-653: a da pagina dos gestores noutro endereco, noutra porta ou com as rotas da outra, punha-a na Internet."""
        for nome, mexer in (
            ("traefik-gestao", lambda p, c: c["ports"][0].pop("hostIP")),
            ("traefik-gestao", lambda p, c: c["ports"][0].update(hostPort="443")),
            ("traefik-gestao", lambda p, c: p.update(hostNetwork="true")),
            ("traefik-gestao", lambda p, c: c["args"].remove("--providers.kubernetesingress.ingressclass=traefik-gestao")),
            ("traefik", lambda p, c: c["args"].append("--providers.kubernetesingress.ingressclass=traefik-gestao")),
        ):
            self.objectos = lint.instalados(RAIZ)
            modelo = self.do("Deployment", nome)["spec"]["template"]["spec"]
            mexer(modelo, modelo["containers"][0])
            self.assertIn(f"{nome}: ", self.achados())
        self.objectos = lint.instalados(RAIZ)
        self.do("Deployment", "traefik-gestao")["metadata"]["name"] = "outro"
        self.assertIn("esperavam-se", self.achados())

    def test_a_pilha_nao_entra_no_espaco_da_entrada(self) -> None:
        self.objectos["rota-publica.yaml"].append({"kind": "Secret", "metadata": {"name": "valores", "namespace": "kamba-entrada"}})
        self.assertIn("Secret/valores nao e da entrada", self.achados())
        self.objectos["rota-publica.yaml"][-1] = {"kind": "StatefulSet", "metadata": {"name": "base", "namespace": "kamba-entrada"}}
        self.assertIn("StatefulSet/base nao e da entrada", self.achados())

    def test_um_papel_que_a_api_preenche(self) -> None:
        papel = self.do("ClusterRole", "kamba-traefik")
        papel["aggregationRule"] = {"clusterRoleSelectors": [{"matchLabels": {"x": "y"}}]}
        self.assertIn("`kamba-traefik`, que nao esta aqui", self.achados())
        del papel["aggregationRule"], papel["rules"]
        self.assertIn("`kamba-traefik`, que nao esta aqui", self.achados())

    def test_o_traefik_com_outra_conta_ou_a_montar_o_disco(self) -> None:
        modelo = self.do("Deployment", "traefik")["spec"]["template"]["spec"]
        modelo["volumes"].append({"name": "no", "hostPath": {"path": "/"}})
        self.assertIn("monta mais do que", self.achados())
        modelo["serviceAccountName"] = "porta"
        self.assertIn("corre com a conta `porta`", self.achados())
        self.do("Deployment", "traefik")["metadata"]["name"] = "outro"
        self.assertIn("corre com a conta `porta`", self.achados())

    def test_uma_ligacao_nos_manifestos_da_pilha(self) -> None:
        self.objectos["prod/20-dns.yaml"].append({
            "kind": "ClusterRoleBinding", "metadata": {"name": "x"}, "roleRef": {"kind": "ClusterRole", "name": "kamba-prod-dns"},
            "subjects": [{"kind": "Group", "name": "system:authenticated"}],
        })
        self.assertIn("em todo o cluster", self.achados())

    def test_o_espaco_da_pilha_nao_sai_do_ficheiro(self) -> None:
        """Visto no ensaio: o k3s apagava o espaco, com a base dentro. Passa-lo para outro ficheiro nao chega."""
        espaco = self.do("Namespace", "kamba-@AMBIENTE@")
        self.objectos["entrada.yaml"].remove(espaco)
        self.objectos["espaco-da-entrada.yaml"].append(espaco)
        self.assertIn("o k3s apagava-o", self.achados())


class TestProdNaoRefereStaging(unittest.TestCase):
    def test_o_compose_de_prod_nao_nomeia_nenhum(self):
        self.assertEqual(lint.refere(PROD, lint.proprios(RAIZ)), [])

    def test_os_ficheiros_proprios_sao_todos(self):
        proprios = lint.proprios(RAIZ)
        self.assertLessEqual({gerar.ENVOY, gerar.BORDA, gerar.SAIDAS, fonte.LISTA, fonte.COMPOSE}, proprios)
        self.assertLessEqual({f"{gerar.MANIFESTOS}/{n}.yaml" for n in SERVICOS}, proprios)

    def test_canario_cada_ficheiro_e_cada_forma(self):
        proprios = lint.proprios(RAIZ)
        linha = "      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"
        self.assertEqual(PROD.count(linha), 1)
        for ficheiro in sorted(proprios):
            origem = "../../" + ficheiro
            with self.subTest(ficheiro):
                achados = lint.refere(PROD.replace(linha, f"      - {origem}:/x:ro\n"), proprios)
                self.assertEqual(achados, [f"- {origem}:/x:ro", f"volume: {origem}"])
        for forma in (
            "      - ../k3s/staging:/x:ro\n", "      - ../k3s:/x:ro\n", "      - ./Staging/Caddyfile:/x:ro\n",
            "      - ../k3s/../k3s/staging/envoy.yaml:/x:ro\n", linha + "    env_file: ../envs/staging/env.yaml\n",
            linha + "    extends:\n      file: docker-compose.staging.yml\n", '      - "../k3s/staging/saidas.yaml:/x"\n',
            linha + "    x-y: ../k3s/staging/manifestos/\n", "      - /opt/kamba/infra/k3s/staging/envoy.yaml:/x:ro\n",
        ):
            with self.subTest(forma):
                self.assertNotEqual(lint.refere(PROD.replace(linha, forma), proprios), [])

    def test_canario_a_pasta_mae_e_a_origem_que_so_se_sabe_la(self):
        """Montar uma pasta que os traz, sem os nomear; ou uma origem com omissao."""
        proprios = lint.proprios(RAIZ)
        linha = "      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"
        for origem in (
            "./", ".", "..", "../", "../../infra", "../..", "./..", "../compose", "/", "${X:-.}/staging/Caddyfile",
            "${X:-../k3s}/staging", "${X}/a", "$" + "{X:?y}/../k3s", "${X:?y}",
        ):
            for forma in (f"      - {origem}:/x:ro\n", f'      - "{origem}:/x"\n',
                          f"      - type: bind\n        source: {origem}\n        target: /x\n"):
                with self.subTest(forma):
                    self.assertNotEqual(lint.refere(PROD.replace(linha, forma), proprios), [])
        for limpa in ("./caddy", "${KAMBA_SEGREDOS_DIR:?o deploy}/com.env", "/etc/kamba", "volume-x"):
            with self.subTest(limpa):
                self.assertEqual(lint.refere(PROD.replace(linha, f"      - {limpa}:/x:ro\n"), proprios), [])

    def test_um_comentario_nao_conta(self):
        self.assertEqual(lint.refere(PROD + "# ../k3s/staging/envoy.yaml\n", lint.proprios(RAIZ)), [])


class TestOsValoresDeProd(unittest.TestCase):
    """Linha (v) do ADR-L013: o manifesto toma o valor de `prod`."""

    def test_o_prometheus_guarda_o_que_prod_guarda(self):
        leitor = fonte.Leitor(RAIZ, fonte.PROD)
        prod = leitor.lista(leitor.compose.servicos["prometheus"][1], "command")
        contentor = lint.implantacoes(OBJECTOS)["prometheus"]["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(contentor["args"], prod)

    def test_o_lancador_e_o_de_prod(self):
        self.assertIn(f"source: ./{gerar.LANCADOR.removeprefix('infra/compose/')}\n", PROD)


if __name__ == "__main__":
    unittest.main()
