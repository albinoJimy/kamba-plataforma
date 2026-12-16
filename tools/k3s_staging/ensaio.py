"""O ensaio do KAM-272 num k3s de um no, em contentor: o que cabe, e o que se mede.

    python -m k3s_staging.ensaio --artefactos <volume> --relatorio <ficheiro.json> [--espera 600] [--manter]

O volume e o que o ensaio do KAM-271 enche, com o binario e as imagens do k3s ja obtidos e
conferidos; monta-se so de leitura, e as somas conferem-se outra vez antes de os usar.

Nao corre no CI. Levanta **uma parte** da pilha (`PARTE`), porque a maquina de
desenvolvimento nao tem memoria para ela toda, com os manifestos versionados e o
`aplicar` verdadeiro. Mudam duas coisas, e so no ensaio: o pedido de memoria de cada
contentor (o limite fica), e o conjunto dos servicos. As imagens entram por `ctr`, ja com o
nome por *digest*: o ensaio nao prova o registo, que e do KAM-271.

Mede: todos os manifestos aceites pela API (`--dry-run=server`); um passo que falha e o
servico que por isso nao arranca; a preparacao e uma segunda corrida; as sondas e os
reinicios; as saidas de dentro de dois Pods; as redes; e o endurecimento dentro do
contentor. O relatorio leva codigos, nomes e contagens, e nenhum valor.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

from . import aplicar, fonte, gerar, lint, valores

RAIZ = Path(__file__).resolve().parents[2]
CONTENTOR = "kam272-k3s"
VOLUME = "kam272-k3s"
#: A base do no e a das imagens Python do repositorio.
IMAGEM_DO_NO = (
    "ghcr.io/albinojimy/kamba/espelho/python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1"
)
PARTE = ("postgres", "queue", "seaweedfs", "proxy-saida", "proxy-tls", "gwy", "idx", "registo-pg", "worker-canal-ponte-idx")
PROPRIAS = {"db/Dockerfile": "kam272-db", "services/agr/Dockerfile": "kam272-agr", "services/gwy/Dockerfile": "kam272-gwy",
            "services/worker-canal/Dockerfile": "kam272-worker-canal"}
#: O binario do k3s v1.37.2+k3s1 (amd64), do `sha256sum-amd64.txt` da versao.
SOMA_DO_K3S = "265b3ee6a3198ef14033c63ef46cbb32370d83795199fb6d1b01f21575eddbda"
IMAGENS_DO_K3S = "k3s-airgap-images-amd64.tar.zst"
SOMA_DAS_IMAGENS = "35a5af1e69b57b8b627a4f6b1c29ea104209b661067b8c97fd40dc3f860bfcd2"
PORTA = 16443
DENTRO = "/var/lib/rancher/k3s"


def docker(*args: str, entrada: str | None = None, exige: bool = True, tempo: float = 1800) -> str:
    r = subprocess.run(
        ["docker", *args], input=entrada, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=tempo,
    )
    if exige and r.returncode != 0:
        raise RuntimeError(f"docker {args[0]}: {r.stderr[-800:]}")
    return r.stdout


def k3s(*args: str, exige: bool = True) -> str:
    return docker("exec", CONTENTOR, "k3s", *args, exige=exige)


# ----------------------------------------------------------------- o cluster


def levantar(artefactos: str, pasta: Path) -> Path:
    descer()
    docker("volume", "create", VOLUME)
    docker(
        "run", "-d", "--name", CONTENTOR, "--privileged", "--tmpfs", "/run", "--hostname", "no-1",
        "-v", f"{VOLUME}:{DENTRO}", "-v", "/var/lib/kubelet", "-v", f"{artefactos}:/artefactos:ro",
        "-p", f"127.0.0.1:{PORTA}:6443", IMAGEM_DO_NO, "sh", "-c",
        f'(echo "{SOMA_DO_K3S}  /artefactos/k3s"; echo "{SOMA_DAS_IMAGENS}  /artefactos/{IMAGENS_DO_K3S}")'
        f' | sha256sum -c && install -m 755 /artefactos/k3s /usr/local/bin/k3s && mkdir -p {DENTRO}/agent/images'
        f' && cp /artefactos/{IMAGENS_DO_K3S} {DENTRO}/agent/images/ && exec /usr/local/bin/k3s "$@"', "k3s", "server",
        "--disable=traefik,servicelb,metrics-server,coredns", "--tls-san=127.0.0.1",
        "--disable-helm-controller", "--disable-cloud-controller",
        "--kubelet-arg=eviction-hard=memory.available<50Mi", "--egress-selector-mode=disabled",
    )
    ate(lambda: "Ready" in k3s("kubectl", "get", "nodes", exige=False).split(), 600, "o no pronto")
    texto = docker("exec", CONTENTOR, "cat", "/etc/rancher/k3s/k3s.yaml")
    caminho = pasta / "kubeconfig"
    caminho.write_text(texto.replace("127.0.0.1:6443", f"127.0.0.1:{PORTA}"), encoding="utf-8", newline="\n")
    return caminho


def descer() -> None:
    docker("rm", "-fv", CONTENTOR, exige=False)
    docker("volume", "rm", VOLUME, exige=False)


def imagem_do_k3s(imagem: str) -> str:
    """Da a imagem que o k3s ja trouxe o nome por digest, e devolve o digest que la tem."""
    etiqueta, _, fixado = imagem.partition("@")
    completa = f"docker.io/{etiqueta}"
    for nome in (f"{completa}@{fixado}", f"{completa.rpartition(':')[0]}@{fixado}"):
        k3s("ctr", "-n", "k8s.io", "images", "tag", "--force", completa, nome)
    linha = next(x for x in k3s("ctr", "-n", "k8s.io", "images", "ls").splitlines() if x.startswith(completa + " "))
    return next(x for x in linha.split() if x.startswith("sha256:"))


def ate(condicao, segundos: float, o_que: str) -> None:
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        if condicao():
            return
        time.sleep(3)
    raise RuntimeError(f"passou do tempo: {o_que}")


def _passar(imagem: str) -> None:
    """Uma imagem local, do Docker para o no. Levanta `CalledProcessError` se nao entrar."""
    guardar = ["docker", "save", "--platform", "linux/amd64", imagem]
    with subprocess.Popen(guardar, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as sair:
        subprocess.run(
            ["docker", "exec", "-i", CONTENTOR, "k3s", "ctr", "-n", "k8s.io", "images", "import", "-"],
            stdin=sair.stdout, check=True, capture_output=True,
        )


def _plana(imagem: str, nome: str) -> None:
    """A mesma arvore de ficheiros numa camada so: o Docker local perdeu uma camada comprimida."""
    configuracao = json.loads(docker("image", "inspect", imagem))[0]["Config"]
    mudancas = [f"ENV {v.partition('=')[0]}={json.dumps(v.partition('=')[2])}" for v in configuracao.get("Env") or []]
    mudancas += [f"WORKDIR {configuracao['WorkingDir']}"] if configuracao.get("WorkingDir") else []
    for chave in ("Entrypoint", "Cmd"):
        if configuracao.get(chave):
            mudancas.append(f"{chave.upper()} {json.dumps(configuracao[chave])}")
    contentor = docker("create", "--pull=never", imagem).strip()
    try:
        args = [x for m in mudancas for x in ("--change", m)]
        with subprocess.Popen(["docker", "export", contentor], stdout=subprocess.PIPE) as sair:
            subprocess.run(["docker", "import", *args, "-", nome], stdin=sair.stdout, check=True, capture_output=True)
    finally:
        docker("rm", "-f", contentor)


def importar(imagens: Iterable[str]) -> dict[str, str]:
    """{imagem local: o nome por digest com que fica no no}."""
    nomes = {}
    for imagem in sorted(set(imagens)):
        etiqueta, _, fixado = imagem.partition("@")
        repositorio = etiqueta.split(":")[0]
        local = f"kam272.local/{repositorio}:ensaio"
        docker("tag", f"{repositorio}@{fixado}" if fixado else imagem, local)
        try:
            _passar(local)
        except subprocess.CalledProcessError:
            _plana(imagem, local)
            _passar(local)
        linha = next(x for x in k3s("ctr", "-n", "k8s.io", "images", "ls").splitlines() if x.startswith(local + " "))
        digest = next(p for p in linha.split() if p.startswith("sha256:"))
        if fixado:
            completo = repositorio if "." in repositorio.split("/")[0] else (
                f"docker.io/{repositorio}" if "/" in repositorio else f"docker.io/library/{repositorio}"
            )
            nome = f"{completo}:{etiqueta.partition(':')[2]}@{fixado}"
            referencias = [nome, f"{completo}@{fixado}"]
        else:
            nome = f"kam272.local/{repositorio}@{digest}"
            referencias = [nome]
        for referencia in referencias:
            k3s("ctr", "-n", "k8s.io", "images", "tag", "--force", local, referencia)
        nomes[imagem] = nome
    return nomes


# ----------------------------------------------------------- o que se muda


def sem_pedidos(objecto: dict) -> dict:
    """O limite fica; o pedido e o minimo, para caber nesta maquina."""
    objecto = json.loads(json.dumps(objecto))
    if objecto["kind"] in ("Deployment", "Job"):
        for c in objecto["spec"]["template"]["spec"]["containers"]:
            c["resources"]["requests"] = {"cpu": "10m", "memory": "16Mi"}
    if objecto["kind"] == "Deployment" and objecto["metadata"]["name"] == gerar.DNS:
        objecto["spec"]["replicas"] = 1
    return objecto


class ClusterDoEnsaio(aplicar.Cluster):
    def aplicar(self, objectos: list[dict]) -> None:
        meus = [
            sem_pedidos(o) for o in objectos
            if o["kind"] != "Deployment" or o["metadata"]["name"] in (*PARTE, gerar.DNS)
        ]
        super().aplicar(meus)

    def prontos(self, implantacoes: Iterable[str]) -> None:
        super().prontos([n for n in implantacoes if n in (*PARTE, gerar.DNS)])


# ---------------------------------------------------------------- as medidas


class Medida:
    def __init__(self, cluster: aplicar.Cluster, configuracao: Path | None, imagens: Path) -> None:
        self.cluster = cluster
        self.configuracao = configuracao
        self.imagens = imagens
        self.relatorio: dict[str, object] = {}

    def preparar(self, configuracao: Path | None = None) -> int:
        opcoes = argparse.Namespace(
            ambiente="staging", kubeconfig=self.cluster.kubeconfig, contexto="default",
            configuracao=configuracao or self.configuracao, imagens=self.imagens, ensaio=True,
            espera=600,
        )
        return aplicar.correr(RAIZ, opcoes, cluster_de=lambda *_: self.cluster)

    def preparar_recusado(self) -> str:
        try:
            return f"aplicou: {self.preparar()}"
        except aplicar.Recusado as erro:
            return str(erro)

    def objecto(self, *args: str) -> dict:
        return json.loads(self.cluster.exigir("get", *args, "-o", "json"))

    def pods(self) -> dict[str, dict]:
        return {
            p["metadata"]["name"]: p for p in self.objecto("pods")["items"]
            if p["metadata"]["labels"].get(gerar.NOME, "").startswith("passo-") is False
        }

    def versoes(self) -> dict[str, str]:
        """O que o `aplicar` escreveu em cada objecto: a hora da ultima escrita dele, e a geracao.

        Nao a `resourceVersion`: o cluster muda-a sozinho depois de criar (a proteccao de um
        volume, o estado de uma implantacao), e isso nao e o `aplicar` a aplicar nada de novo.
        Uma aplicacao que nao muda nada nao escreve, e a hora fica.
        """
        # Sem `secrets`: pedi-los traz os valores para esta maquina (achado da revisao do KAM-294).
        tipos = "deployments,services,configmaps,networkpolicies,persistentvolumeclaims,serviceaccounts"
        resultado = {}
        # Sem `--show-managed-fields` o `kubectl` nao devolve quem escreveu, e a medida ficava vazia.
        for o in self.objecto(tipos, "--show-managed-fields")["items"]:
            meta = o["metadata"]
            if meta["name"].startswith("passo-"):
                continue
            horas = [m.get("time") for m in meta.get("managedFields", []) if m.get("manager") == aplicar.GESTOR]
            if not horas:
                continue
            resultado[f"{o['kind']}/{meta['name']}"] = f"{max(horas)} {meta.get('generation', '-')}"
        return resultado | {p: x["metadata"]["uid"] for p, x in self.pods().items()}

    def dentro(self, servico: str, *comando: str) -> tuple[int, str]:
        r = self.cluster.correr("exec", f"deployment/{servico}", "--", *comando)
        return r.returncode, (r.stdout + r.stderr).strip()

    # -- os criterios

    def esquema(self) -> None:
        objectos = [sem_pedidos(o) for f in lint.ler(RAIZ).values() for o in f]
        for o in objectos:
            if o["kind"] == "Deployment" and o["metadata"]["name"] != gerar.DNS:
                modelo = o["spec"]["template"]
                modelo["spec"]["containers"][0].setdefault("image", "exemplo.invalid/x@sha256:" + "0" * 64)
                if modelo["spec"]["dnsPolicy"] == "None":
                    modelo["spec"]["dnsConfig"] = aplicar.nomes("192.0.2.1")
        r = self.cluster.correr(
            "apply", "--server-side", "--dry-run=server", "--validate=strict", "-f", "-",
            entrada=json.dumps({"apiVersion": "v1", "kind": "List", "items": objectos}),
        )
        self.relatorio["esquema"] = {
            "objectos": len(objectos), "aceites": len(r.stdout.splitlines()), "codigo": r.returncode,
            "avisos": [x for x in r.stderr.splitlines() if "Warning" in x],
        }

    def passo_que_falha(self, estragado: Path) -> None:
        codigo = self.preparar(estragado)
        existe = self.cluster.correr("get", "configmap", gerar.MARCA).returncode == 0
        # Quem aplicar o manifesto a mao, sem o comando, tambem nao arranca o servico.
        servicos = fonte.ler(RAIZ)
        resolvedor = self.objecto("service", gerar.DNS)["spec"]["clusterIP"]
        imagens = json.loads(self.imagens.read_text(encoding="utf-8"))
        a_mao = [
            aplicar.completar(o, imagens, resolvedor, dict.fromkeys(servicos, "x"))
            for o in lint.ler(RAIZ)["gwy.yaml"]
        ]
        self.cluster.aplicar(a_mao)
        time.sleep(60)
        estados = [
            c["state"] for p in self.pods().values() if p["metadata"]["labels"][gerar.NOME] == "gwy"
            for c in p["status"].get("containerStatuses", [])
        ]
        eventos = self.cluster.exigir("get", "events", "-o", "jsonpath={.items[*].message}")
        self.relatorio["passo que falha"] = {
            "codigo": codigo, "a marca existe": existe, "gwy aplicado a mao, 60 s depois": [list(e)[0] for e in estados],
            "o evento nomeia a marca": f'configmap "{gerar.MARCA}" not found' in eventos,
        }
        self.cluster.exigir("delete", "deployment", "gwy", "--wait=true")

    def duas_vezes(self) -> None:
        inicio = time.monotonic()
        primeira = self.preparar()
        segundos = round(time.monotonic() - inicio)
        self.relatorio["primeira"] = {"codigo": primeira, "segundos": segundos}
        if primeira != 0:
            return
        antes = self.versoes()
        segunda = self.preparar()
        depois = self.versoes()
        self.relatorio["segunda"] = {
            "codigo": segunda, "objectos": len(antes),
            "mudaram": sorted(k for k in antes.keys() | depois.keys() if antes.get(k) != depois.get(k)),
        }

    def saude(self, segundos: int) -> None:
        time.sleep(segundos)
        estados = {}
        for nome, p in self.pods().items():
            for c in p["status"].get("containerStatuses", []):
                estados[nome.rsplit("-", 2)[0] + "/" + nome[-5:]] = {"pronto": c["ready"], "reinicios": c["restartCount"]}
        self.relatorio["saude"] = {"segundos": segundos, "contentores": estados}

    def saidas(self) -> None:
        """De dentro dos Pods: o `gwy` e o `pay` tem destino, e o `idx` nao."""
        node = (
            "const n=require('net');const [h,p,c]=process.argv.slice(1);const s=n.connect(+p,h);"
            "s.setTimeout(8000,()=>{console.log('sem resposta');process.exit(0)});"
            "s.on('error',e=>{console.log(e.code);process.exit(0)});"
            "s.on('connect',()=>{if(!c){console.log('liga');process.exit(0)}"
            "s.write(`CONNECT ${c} HTTP/1.1\\r\\nHost: ${c}\\r\\n\\r\\n`)});"
            "s.on('data',d=>{console.log(String(d).split('\\r\\n')[0]);process.exit(0)})"
        )
        python = (
            "import socket,sys\nh,p=sys.argv[1:3]\n"
            "try:\n s=socket.create_connection((h,int(p)),8);print('liga')\n"
            "except socket.gaierror:print('nome por resolver')\nexcept TimeoutError:print('sem resposta')\n"
            "except OSError as e:print(type(e).__name__)"
        )
        resultado = {}
        for destino in ("graph.facebook.com:443", "api.doppler.com:443", "api.anthropic.com:443", "example.com:443"):
            resultado[f"gwy, pelo proxy, {destino}"] = self.dentro("gwy", "node", "-e", node, "proxy-saida", "3128", destino)[1]
        # KAM-278: do `pay`, a *sandbox* do facilitador abre e a producao dele nao.
        for destino in ("api.sandbox.proxypay.co.ao:443", "api.proxypay.co.ao:443"):
            resultado[f"pay, pelo proxy, {destino}"] = self.dentro("pay", "node", "-e", node, "proxy-saida", "3128", destino)[1]
        proxy = self.endereco("proxy-saida")
        casos = (
            ("gwy", "proxy-saida", "3128"), ("gwy", "postgres", "5432"), ("gwy", "example.com", "443"),
            ("gwy", "1.1.1.1", "443"), ("gwy", "1.1.1.1", "53"),
            ("idx", "proxy-saida", "3128"), ("idx", proxy, "3128"), ("idx", "postgres", "5432"),
            ("idx", "example.com", "443"), ("idx", "1.1.1.1", "443"), ("idx", "1.1.1.1", "53"),
            ("registo-pg", "postgres", "5432"), ("registo-pg", self.endereco("postgres"), "5432"),
            ("registo-pg", "kubernetes.default.svc.cluster.local", "443"), ("registo-pg", self.api(), "443"),
        )
        for quem, anfitriao, porta in casos:
            if quem == "gwy":
                saida = self.dentro(quem, "node", "-e", node, anfitriao, porta)[1]
            else:
                saida = self.dentro(quem, "python", "-c", python, anfitriao, porta)[1]
            # Um endereco nao fica no relatorio: diz-se de quem e.
            alvo = {proxy: "proxy-saida, pelo endereco", self.endereco("postgres"): "postgres, pelo endereco",
                    self.api(): "a API do cluster, pelo endereco"}.get(anfitriao, anfitriao)
            resultado[f"{quem} -> {alvo}:{porta}"] = saida.splitlines()[-1] if saida else ""
        self.relatorio["saidas"] = resultado

    def endereco(self, servico: str) -> str:
        return next(p["status"]["podIP"] for p in self.pods().values() if p["metadata"]["labels"][gerar.NOME] == servico)

    def api(self) -> str:
        return json.loads(self.cluster.exigir("get", "service", "kubernetes", "-n", "default", "-o", "json"))["spec"]["clusterIP"]

    def endurecimento(self) -> None:
        resultado = {}
        for servico in ("gwy", "idx", "postgres", "proxy-tls"):
            resultado[servico] = {
                "uid:gid": self.dentro(servico, "sh", "-c", "id -u; id -g")[1].split(),
                "escrever na raiz": self.dentro(servico, "sh", "-c", "touch /x")[0],
                "capacidades efectivas": self.dentro(servico, "sh", "-c", "grep CapEff /proc/1/status")[1].split()[-1],
                "sem novos privilegios": self.dentro(servico, "sh", "-c", "grep NoNewPrivs /proc/1/status")[1].split()[-1],
                "memory.max": self.dentro(servico, "cat", "/sys/fs/cgroup/memory.max")[1],
                "memory.swap.max": self.dentro(servico, "cat", "/sys/fs/cgroup/memory.swap.max")[1],
                "montagem de /tmp": self.dentro(servico, "sh", "-c", "grep ' /tmp ' /proc/mounts")[1].split()[-3:-2],
                "credencial do cluster": self.dentro(servico, "sh", "-c", "ls /var/run/secrets 2>/dev/null | wc -l")[1],
            }
        self.relatorio["endurecimento"] = resultado


# ------------------------------------------------------------------- correr


def estragada(pasta: Path) -> Path:
    """A configuracao com a base errada: o primeiro passo falha, e os outros nao correm."""
    texto = (RAIZ / valores.CONFIGURACAO).read_text(encoding="utf-8")
    caminho = pasta / "configuracao-estragada.yaml"
    caminho.write_text(texto.replace("KAMBA_DB_NAME: kamba_platform", "KAMBA_DB_NAME: nao_existe"), encoding="utf-8")
    return caminho


def segredos_no_no() -> int:
    """O comando `segredos`, pelo `docker exec` em vez do `ssh`: o guiao e o mesmo."""
    opcoes = argparse.Namespace(ambiente="staging", pais="ZZ", commit="ensaio", configuracao=None)
    # A chave da Meta e de terceiros: no ensaio, inventada e dada pelo ambiente do no, que e a porta
    # por onde o Doppler a dara. Com o prefixo que o simulador da Meta usa: nao serve para nada real.
    meta = "KAMBA_SECRET_" + "META_APP_SECRET=ensaio-" + __import__("secrets").token_hex(16)
    transporte = ["docker", "exec", "-i", "-e", meta, CONTENTOR, "python3", "-"]
    return valores.comando(RAIZ, opcoes, transporte=transporte)


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio do KAM-272")
    analisador.add_argument("--artefactos", required=True, help="o volume do Docker com o binario do k3s")
    analisador.add_argument("--relatorio", type=Path, required=True)
    analisador.add_argument("--espera", type=int, default=600)
    analisador.add_argument("--manter", action="store_true")
    opcoes = analisador.parse_args()
    with tempfile.TemporaryDirectory() as bruta:
        pasta = Path(bruta)
        try:
            return _correr(opcoes, pasta)
        finally:
            if not opcoes.manter:
                descer()


def _correr(opcoes: argparse.Namespace, pasta: Path) -> int:
    kubeconfig = levantar(opcoes.artefactos, pasta)
    servicos = fonte.ler(RAIZ)
    de_terceiros = {s.imagem for n, s in servicos.items() if n in (*PARTE, "chatwoot") and s.imagem}
    nomes = importar([*de_terceiros, *PROPRIAS.values()])
    todas = {s.dockerfile for s in servicos.values() if s.dockerfile} | {aplicar.DB}
    imagens = pasta / "imagens.json"
    nossas = {o: nomes[PROPRIAS.get(o, PROPRIAS[aplicar.DB])] for o in todas}
    imagens.write_text(json.dumps(nossas), encoding="utf-8")
    cluster = ClusterDoEnsaio(kubeconfig, "default", 600)
    estragado = estragada(pasta)
    medida = Medida(cluster, None, imagens)
    medida.relatorio["o resolvedor, no k3s"] = {
        "fixado": gerar.DNS_IMAGEM.partition("@")[2], "o que o k3s traz": imagem_do_k3s(gerar.DNS_IMAGEM),
    }
    # O que a instalacao escreve (KAM-271): sem isto, o `aplicar` recusa.
    sem_identidade = medida.preparar_recusado()
    k3s("kubectl", "-n", "kube-system", "create", "configmap", aplicar.IDENTIDADE, "--from-literal=ambiente=staging")
    medida.relatorio["sem a identidade do cluster"] = sem_identidade
    # A entrada que a instalacao escreve (KAM-271), com um nome que nao existe: o guiao le dela
    # o endereco publico do Chatwoot.
    aplicar.Cluster.aplicar(cluster, [gerar.espaco(), {
        "apiVersion": "networking.k8s.io/v1", "kind": "Ingress",
        "metadata": {"name": "entrada", "namespace": gerar.ESPACO},
        "spec": {"rules": [{"host": "kamba-staging.invalid"}]},
    }])
    medida.relatorio["segredos no no"] = segredos_no_no()
    aplicar.Cluster.aplicar(cluster, [gerar.espaco()])
    for passo in (
        medida.esquema, lambda: medida.passo_que_falha(estragado), medida.duas_vezes, medida.endurecimento,
        medida.saidas, lambda: medida.saude(opcoes.espera),
    ):
        try:
            passo()
        finally:
            opcoes.relatorio.write_text(
                json.dumps(medida.relatorio, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
