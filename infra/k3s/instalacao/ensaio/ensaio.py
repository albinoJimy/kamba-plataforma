"""O ensaio da instalacao sem os servidores: tres nos descartaveis em Docker (KAM-271).

    python infra/k3s/instalacao/ensaio/ensaio.py [passo ...]

Sem passos corre-os todos pela ordem de `PASSOS`; `limpar` apaga o que o ensaio criou.
Cada no e um Debian com systemd e duas redes Docker: uma faz de rede privada e a
outra de Internet. Corre o `instalar.sh` verdadeiro, com o binario e as imagens das
somas fixadas. So toca no que tem o prefixo `kam271-`, e nunca le um kubeconfig desta
maquina: o `kubectl` e sempre o de dentro do no.

O que isto nao prova: os servidores verdadeiros, o dominio e a cadeia publica.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
INSTALACAO = AQUI.parent
RAIZ = INSTALACAO.parents[2]
# O servidor ACME: le-se do YAML, onde o inventario das imagens tambem o ve.
(IMAGEM_PEBBLE,) = re.findall(r"^  - image: (\S+@sha256:[0-9a-f]{64})$",
                              (AQUI / "imagens-do-ensaio.yaml").read_text(encoding="utf-8"), flags=re.M)
IMAGEM = "python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1"
NO = "kam271-no"
NOS = ["kam271-a", "kam271-b", "kam271-c"]
PRIVADA, PUBLICA, ARTEFACTOS = "kam271-privada", "kam271-publica", "kam271-artefactos"
DOMINIO = "loja.kam271.test"
KUBECTL = ["k3s", "kubectl"]
#: O commit da `main` com a rota e o certificado ainda no espaco da pilha: de onde a `passagem` parte (KAM-581).
ANTES_DO_KAM_581 = "d59bb6fd120f9c9dd55afefcb11e0cc235fd1a4b"


class FalhouError(Exception):
    pass


def docker(*argumentos: str, entrada: str | None = None, falha: bool = True) -> str:
    feito = subprocess.run(
        ["docker", *argumentos], input=entrada, capture_output=True, text=True, encoding="utf-8"
    )
    if falha and feito.returncode != 0:
        raise FalhouError(f"docker {' '.join(argumentos[:4])}: {feito.stdout[-600:]}{feito.stderr[-1200:]}")
    return feito.stdout.strip()


def no(nome: str, *comando: str, entrada: str | None = None, falha: bool = True) -> str:
    return docker("exec", *(["-i"] if entrada is not None else []), nome, *comando, entrada=entrada, falha=falha)


def kubectl(*argumentos: str, entrada: str | None = None, falha: bool = True, por: str = NOS[0]) -> str:
    return no(por, *KUBECTL, *argumentos, entrada=entrada, falha=falha)


def exigir(condicao: object, o_que: str) -> None:
    if not condicao:
        raise FalhouError(o_que)
    print(f"  ok: {o_que}", flush=True)


def esperar(o_que: str, prova, segundos: int = 300):
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        valor = prova()
        if valor:
            print(f"  ok: {o_que}", flush=True)
            return valor
        time.sleep(3)
    raise FalhouError(f"nao aconteceu em {segundos}s: {o_que}")


def ip(contentor: str, rede: str) -> str:
    return docker("inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{rede}").IPAddress}}}}', contentor)


def interface(contentor: str, rede: str) -> str:
    linhas = no(contentor, "ip", "-o", "-4", "addr").splitlines()
    return next(li.split()[1] for li in linhas if f" {ip(contentor, rede)}/" in li)


# ------------------------------------------------------------------- passos


def preparar() -> None:
    """As redes, os artefactos com a soma conferida, e a imagem do no."""
    for rede in (PRIVADA, PUBLICA):
        if not docker("network", "ls", "-q", "--filter", f"name=^{rede}$"):
            docker("network", "create", rede)
    docker("volume", "create", ARTEFACTOS)
    print(docker(
        "run", "--rm", "--name", "kam271-obter", "-v", f"{INSTALACAO}:/instalacao:ro",
        "-v", f"{ARTEFACTOS}:/artefactos", IMAGEM, "python", "-B", "/instalacao/obter.py", "/artefactos",
    ))
    docker("build", "-q", "-t", NO, str(AQUI))
    print("  pacotes: " + docker(
        "run", "--rm", NO, "dpkg-query", "-W", "-f", "${Package}=${Version} ",
        "systemd", "nftables", "iproute2", "zstd", "openssl",
    ))


def recusar() -> None:
    """A recusa do ambiente, dentro de um no, antes de ele mudar."""
    nome = "kam271-recusa"
    docker("rm", "-f", nome, falha=False)
    docker("run", "-d", "--name", nome, NO, "sleep", "600")
    docker("cp", f"{INSTALACAO}/.", f"{nome}:/instalacao")
    try:
        for ambiente in ("prod", "dev", ""):
            no(nome, "sh", "-c", f"echo KAMBA_ENV={ambiente} > /no.env")
            for opcao in (ambiente, "staging"):
                feito = subprocess.run(
                    ["docker", "exec", nome, "bash", "/instalacao/instalar.sh", "--ambiente", opcao,
                     "--config", "/no.env", "--artefactos", "/x"],
                    capture_output=True, text=True, encoding="utf-8",
                )
                exigir(
                    feito.returncode == 3 and f"'{ambiente or 'vazio'}'" in feito.stderr,
                    f"recusa --ambiente '{opcao}' com KAMBA_ENV='{ambiente}': {feito.stderr.strip()}",
                )
        feito = subprocess.run(
            ["docker", "exec", nome, "bash", "-c", "echo KAMBA_ENV=staging > /no.env; bash /instalacao/instalar.sh "
             "--ambiente staging --config /no.env --artefactos /x"],
            capture_output=True, text=True, encoding="utf-8",
        )
        exigir(feito.returncode == 3 and "deste servidor" in feito.stderr, "recusa um servidor sem marca")
        exigir("/etc/kamba" not in docker("diff", nome), "nada escrito em /etc/kamba")
    finally:
        docker("rm", "-f", nome)


def criar_no(nome: str) -> None:
    docker(
        "run", "-d", "--name", nome, "--hostname", nome, "--privileged", "--cgroupns", "private",
        "--network", f"name={PUBLICA},gw-priority=1" + (f",alias={DOMINIO}" if nome == NOS[0] else ""),
        "--network", f"name={PRIVADA}",
        "--tmpfs", "/run", "--tmpfs", "/tmp",
        "-v", f"{nome}:/var/lib/rancher", "-v", f"{ARTEFACTOS}:/artefactos:ro",
        "-v", "/lib/modules:/lib/modules:ro", NO,
    )
    docker("cp", f"{INSTALACAO}/.", f"{nome}:/instalacao")
    no(nome, "sh", "-c", "mkdir -p /etc/kamba; echo KAMBA_ENV=staging > /etc/kamba/ambiente")
    # So do ensaio: nesta maquina um `fdatasync` demora mais de 1 s e o processador e
    # partilhado, e o k3s reinicia-se por perder a lideranca. A instalacao nao leva isto.
    lideranca = ["leader-elect-lease-duration=120s", "leader-elect-renew-deadline=100s", "leader-elect-retry-period=10s"]
    folga = {
        "etcd-arg": ["unsafe-no-fsync=true", "heartbeat-interval=500", "election-timeout=5000"],
        "kube-controller-manager-arg": lideranca,
        "kube-scheduler-arg": lideranca,
        "kube-cloud-controller-manager-arg": lideranca,
    }
    no(nome, "mkdir", "-p", "/etc/rancher/k3s/config.yaml.d")
    no(nome, "sh", "-c", "cat > /etc/rancher/k3s/config.yaml.d/ensaio.yaml", entrada=json.dumps(folga))
    esperar(f"systemd de pe em {nome}", lambda: no(nome, "systemctl", "is-system-running", falha=False)
            in ("running", "degraded"), 60)


def configurar(nome: str, dominio: bool = False) -> None:
    primeiro = nome == NOS[0]
    linhas = {
        "KAMBA_ENV": "staging", "KAMBA_PAPEL": "primeiro" if primeiro else "junta",
        "KAMBA_NO_NOME": nome, "KAMBA_IP_PRIVADO": ip(nome, PRIVADA),
        "KAMBA_IF_PRIVADA": interface(nome, PRIVADA), "KAMBA_PRIMEIRO_IP": ip(NOS[0], PRIVADA),
        "KAMBA_IFS_PUBLICAS": interface(nome, PUBLICA),
        "KAMBA_PORTAS_PUBLICAS": "80 443" if primeiro else "", "KAMBA_ENTRADA": "sim" if primeiro else "nao",
        "KAMBA_NOS": "3",
    }
    if primeiro:
        linhas |= {"KAMBA_PORTA_DA_ENTRADA": "443", "KAMBA_PORTA_HTTP": "80"}
    if dominio:
        linhas |= {
            "KAMBA_DOMINIO": DOMINIO, "KAMBA_ACME_EMAIL": f"ninguem@{DOMINIO}",
            "KAMBA_ACME_DIRECTORIO": f"https://{ip('kam271-pebble-rede', PUBLICA)}:14000/dir",
            "KAMBA_ACME_CA": "/acme-ca.pem",
        }
    no(nome, "sh", "-c", "cat > /no.env", entrada="".join(f"{k}={v}\n" for k, v in linhas.items()))


def aplicar(nome: str, pasta: str = "/instalacao") -> int:
    juncao = [] if nome == NOS[0] else ["--juncao", "/juncao"]
    saida = no(nome, "bash", f"{pasta}/instalar.sh", "--ambiente", "staging", "--config", "/no.env",
               "--artefactos", "/artefactos", *juncao)
    ultima = saida.splitlines()[-1]
    print(f"  {ultima}", flush=True)
    return int(ultima.rsplit("=", 1)[1])


def levar_juncao(nome: str) -> None:
    with tempfile.TemporaryDirectory() as pasta:
        docker("cp", f"{NOS[0]}:/etc/kamba/juncao", f"{pasta}/juncao")
        docker("cp", f"{pasta}/juncao", f"{nome}:/juncao")


def instalar() -> None:
    """Os tres nos, do zero."""
    for nome in NOS:
        criar_no(nome)
        configurar(nome)
        if nome != NOS[0]:
            levar_juncao(nome)
        inicio = time.monotonic()
        exigir(aplicar(nome) > 0, f"{nome}: instalado em {time.monotonic() - inicio:.0f}s")
    esperar("tres nos prontos", lambda: kubectl("get", "nodes", "--no-headers").count(" Ready ") == 3)
    for objecto in ("deploy/coredns", "deploy/local-path-provisioner", "deploy/traefik"):
        esperar(f"{objecto} pronto", lambda o=objecto: kubectl(
            "-n", "kube-system", "get", o, "-o", "jsonpath={.status.readyReplicas}", falha=False) == "1")
    esperar("o cluster diz que e staging", lambda: kubectl(
        "-n", "kube-system", "get", "cm", "kamba-ambiente", "-o", "jsonpath={.data.ambiente}", falha=False) == "staging")
    esperar("registo pronto", lambda: kubectl(
        "-n", "kamba-registo", "get", "deploy/registo", "-o", "jsonpath={.status.readyReplicas}", falha=False) == "1")


RETRATO = (
    "find /etc/kamba /etc/rancher /etc/systemd/system /usr/local/bin/k3s "
    "/var/lib/rancher/k3s/agent/images /var/lib/rancher/k3s/server/manifests -type f "
    "-printf '%p %T@ %m %u\\n' 2>/dev/null | sort | sha256sum; "
    "systemctl show -p MainPID -p ActiveEnterTimestampMonotonic k3s kamba-k3s-firewall; nft -s list ruleset "
    "| grep -A20 'table inet kamba_k3s' | head -20"
)


def repetir() -> None:
    """A segunda corrida nao muda nada: nem ficheiro, nem processo, nem regra."""
    for nome in NOS:
        antes = no(nome, "sh", "-c", RETRATO)
        exigir(aplicar(nome) == 0, f"{nome}: segunda corrida com mudancas=0")
        exigir(no(nome, "sh", "-c", RETRATO) == antes, f"{nome}: ficheiros, processos e regras iguais")


POSTGRES = """
apiVersion: apps/v1
kind: StatefulSet
metadata: {name: pg-%(n)s, namespace: kam271}
spec:
  serviceName: pg
  selector: {matchLabels: {app: pg-%(n)s}}
  template:
    metadata: {labels: {app: pg-%(n)s}}
    spec:
      nodeSelector: {kubernetes.io/hostname: %(n)s}
      terminationGracePeriodSeconds: 5
      containers:
        - name: pg
          image: %(imagem)s
          env: [{name: POSTGRES_HOST_AUTH_METHOD, value: trust}, {name: PGDATA, value: /dados/pg}]
          volumeMounts: [{name: dados, mountPath: /dados}]
          readinessProbe: {exec: {command: ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"]}}
  volumeClaimTemplates:
    - metadata: {name: dados}
      spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
"""


def imagem_do_postgres() -> str:
    texto = (RAIZ / "db" / "gate_bd.py").read_text(encoding="utf-8")
    for item in ast.parse(texto).body:
        if isinstance(item, ast.Assign) and getattr(item.targets[0], "id", "") == "IMAGEM":
            # O k3s dentro do Docker nao tem credencial do GHCR: le o Docker Hub,
            # com o mesmo digest que o CI puxa pelo espelho.
            return ast.literal_eval(item.value).removeprefix("ghcr.io/albinojimy/kamba/espelho/")
    raise FalhouError("db/gate_bd.py sem IMAGEM")


def psql(nome: str, sql: str) -> str:
    return kubectl("-n", "kam271", "exec", f"pg-{nome}-0", "--", "psql", "-qtAU", "postgres", "-c", sql, falha=False)


def pronto(nome: str) -> bool:
    return kubectl("-n", "kam271", "get", "pod", f"pg-{nome}-0", "-o",
                   "jsonpath={.status.containerStatuses[0].ready}", falha=False) == "true"


def volumes() -> None:
    """Um Postgres por no; o Pod que se recria e o no que cai encontram os dados."""
    imagem = imagem_do_postgres()
    kubectl("create", "namespace", "kam271", falha=False)
    for nome in NOS:
        kubectl("apply", "-f", "-", entrada=POSTGRES % {"n": nome, "imagem": imagem})
    for nome in NOS:
        esperar(f"Postgres pronto em {nome}", lambda n=nome: pronto(n), 900)
        psql(nome, f"create table if not exists ficou(v text); truncate ficou; insert into ficou values ('{nome}')")
    antes = kubectl("-n", "kam271", "get", "pod", f"pg-{NOS[1]}-0", "-o", "jsonpath={.metadata.uid}")
    kubectl("-n", "kam271", "delete", "pod", f"pg-{NOS[1]}-0", "--wait=true")
    esperar("o Pod recriado e outro", lambda: pronto(NOS[1]) and kubectl(
        "-n", "kam271", "get", "pod", f"pg-{NOS[1]}-0", "-o", "jsonpath={.metadata.uid}", falha=False) != antes)
    exigir(psql(NOS[1], "select v from ficou") == NOS[1], "o Pod recriado encontra os dados")
    docker("stop", "-t", "20", NOS[1])
    esperar("o no caido fica NotReady", lambda: "NotReady" in kubectl("get", "node", NOS[1], "--no-headers", falha=False))
    for nome in (NOS[0], NOS[2]):
        exigir(psql(nome, "select v from ficou") == nome, f"com um no em baixo, os dados de {nome} leem-se")
    docker("start", NOS[1])
    esperar("o no volta", lambda: " Ready " in kubectl("get", "node", NOS[1], "--no-headers", falha=False))
    for nome in NOS:
        esperar(f"os dados de {nome} la estao depois da volta", lambda n=nome: psql(n, "select v from ficou") == n)


def interrompida() -> None:
    """Uma corrida que morre entre escrever e reiniciar nao se perde na seguinte."""
    antes = no(NOS[1], "systemctl", "show", "-p", "MainPID", "k3s")
    no(NOS[1], "touch", "/etc/kamba/.por-reiniciar")
    exigir(aplicar(NOS[1]) == 1, "a corrida seguinte reinicia o k3s")
    exigir(no(NOS[1], "systemctl", "show", "-p", "MainPID", "k3s") != antes, "o processo e outro")


def cifra() -> None:
    """Os Secrets em repouso: cifrados no etcd."""
    estado = no(NOS[0], "k3s", "secrets-encrypt", "status")
    exigir("Encryption Status: Enabled" in estado, "cifra dos Secrets ligada")
    exigir("Active" in estado, "ha uma chave activa")


def registo() -> None:
    """As imagens proprias, duas vezes, e um Pod que corre por digest do registo."""
    relais = "kam271-relais"
    docker("rm", "-f", relais, falha=False)
    codigo = (
        "import socket,threading\n"
        "def passa(a,b):\n"
        "    try:\n"
        "        while (d:=a.recv(65536)): b.sendall(d)\n"
        "    except OSError: pass\n"
        "    finally:\n"
        "        for s in (a,b):\n"
        "            try: s.shutdown(socket.SHUT_RDWR)\n"
        "            except OSError: pass\n"
        "e=socket.create_server(('0.0.0.0',5000))\n"
        "while True:\n"
        "    c,_=e.accept()\n"
        f"    r=socket.create_connection(('{ip(NOS[0], PRIVADA)}',5000))\n"
        "    threading.Thread(target=passa,args=(c,r),daemon=True).start()\n"
        "    threading.Thread(target=passa,args=(r,c),daemon=True).start()\n"
    )
    docker("run", "-d", "--name", relais, "--network", PRIVADA, "-p", "127.0.0.1::5000", IMAGEM, "python", "-c", codigo)
    ligar = docker("port", relais, "5000/tcp").splitlines()[0]
    with tempfile.TemporaryDirectory() as pasta:
        docker("cp", f"{NOS[0]}:/etc/kamba/juncao", f"{pasta}/juncao")
        saida = RAIZ / "infra" / "k3s" / "imagens.local.json"
        retratos = []
        for volta in (1, 2):
            feito = subprocess.run(
                [sys.executable, "-m", "k3s_instalacao", "imagens", "--ambiente", "staging",
                 "--ligar", ligar, "--juncao", f"{pasta}/juncao"],
                cwd=RAIZ / "tools", stdout=subprocess.PIPE, text=True, encoding="utf-8",
            )
            print("  " + feito.stdout.strip().replace("\n", "\n  "), flush=True)
            exigir(feito.returncode == 0, f"volta {volta} do comando das imagens")
            retratos.append(saida.read_text(encoding="utf-8"))
        exigir(retratos[0] == retratos[1], "a mesma arvore da os mesmos digests")
        exigir("enviada" not in feito.stdout, "a segunda volta nao envia nada")
        sem = subprocess.run(
            [sys.executable, "-c",
             "import ssl,socket,sys\n"
             f"c=ssl.create_default_context(cafile=r'{pasta}/juncao/ca.crt')\n"
             f"s=c.wrap_socket(socket.create_connection(('{ligar.rpartition(':')[0]}',{ligar.rpartition(':')[2]})),"
             "server_hostname='registo.kamba.internal')\n"
             "s.sendall(b'GET /v2/ HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n'); print(s.recv(40))"],
            capture_output=True, text=True,
        )
        exigir(sem.returncode != 0 and "ertificate" in sem.stderr, "sem certificado de cliente o registo recusa")
    imagem = json.loads(retratos[0])["db/Dockerfile"]
    # Os manifestos da pilha leem o digest do ficheiro; aqui corre-se um dos seis.
    kubectl("create", "namespace", "kam271", falha=False)
    kubectl("-n", "kam271", "delete", "pod", "propria", "--ignore-not-found", "--wait=true")
    kubectl("-n", "kam271", "run", "propria", f"--image={imagem}", "--restart=Never", "--overrides",
            json.dumps({"spec": {"nodeSelector": {"kubernetes.io/hostname": NOS[2]}}}), "--command", "--", "python", "-c", "print('corri')")
    esperar("um Pod noutro no corre a imagem do registo, por digest", lambda: kubectl(
        "-n", "kam271", "logs", "propria", falha=False) == "corri")
    docker("rm", "-f", relais)


ECO = """
apiVersion: v1
kind: Namespace
metadata: {name: kamba-staging}
---
apiVersion: v1
kind: Pod
metadata: {name: eco, namespace: kamba-staging, labels: {app.kubernetes.io/name: proxy-tls}}
spec:
  containers:
    - name: eco
      image: docker.io/library/%s
      command: ["python", "-c", "%s"]
---
apiVersion: v1
kind: Service
metadata: {name: proxy-tls, namespace: kamba-staging}
spec:
  selector: {app.kubernetes.io/name: proxy-tls}
  ports: [{port: 8443, targetPort: 8443}]
"""
CODIGO_DO_ECO = (
    "import http.server as h\\n"
    "class E(h.BaseHTTPRequestHandler):\\n"
    " def do_GET(s):\\n"
    "  s.send_response(200); s.end_headers()\\n"
    "  s.wfile.write((s.headers.get('X-Forwarded-For','')+'|'+s.headers.get('X-Forwarded-Proto','')).encode())\\n"
    "h.ThreadingHTTPServer(('',8443),E).serve_forever()"
)


def entrada(pasta: str = "/instalacao", espaco: str = "kamba-entrada") -> str:
    """O certificado por ACME e a rota. A cadeia e a do servidor ACME local, e nao publica. Devolve a raiz dela."""
    docker("rm", "-f", "kam271-pebble", "kam271-pebble-rede", falha=False)
    docker("volume", "rm", "kam271-pebble", falha=False)
    # Quem tem o endereco e um contentor a parte: so assim o certificado do Pebble o leva.
    docker("run", "-d", "--name", "kam271-pebble-rede", "--network", PUBLICA, IMAGEM, "sleep", "infinity")
    fixo = ip("kam271-pebble-rede", PUBLICA)
    configuracao = json.dumps({"pebble": {
        "listenAddress": "0.0.0.0:14000", "managementListenAddress": "0.0.0.0:15000",
        "certificate": "/cfg/crt.pem", "privateKey": "/cfg/key.pem", "httpPort": 80, "tlsPort": 443,
    }})
    docker("run", "--rm", "-i", "-v", "kam271-pebble:/cfg", IMAGEM, "sh", "-c",
           f"cat > /cfg/config.json; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes "
           f"-keyout /cfg/key.pem -out /cfg/crt.pem -days 2 -subj /CN=pebble "
           f"-addext subjectAltName=IP:{fixo} 2>/dev/null; chmod 644 /cfg/*", entrada=configuracao)
    docker("run", "-d", "--name", "kam271-pebble", "--network", "container:kam271-pebble-rede",
           "-v", "kam271-pebble:/cfg:ro", "-e", "PEBBLE_VA_NOSLEEP=1", IMAGEM_PEBBLE, "-config", "/cfg/config.json")
    ca = docker("run", "--rm", "-v", "kam271-pebble:/cfg:ro", IMAGEM, "cat", "/cfg/crt.pem")
    no(NOS[0], "sh", "-c", "cat > /acme-ca.pem", entrada=ca + "\n")
    kubectl("apply", "-f", "-", entrada=ECO % (IMAGEM, CODIGO_DO_ECO))
    # So do ensaio: o DNS do cluster nao conhece o dominio `.test`, e o cert-manager
    # confere o desafio por dentro antes de chamar o servidor ACME.
    kubectl("apply", "-f", "-", entrada=json.dumps({
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": "coredns-custom", "namespace": "kube-system"},
        "data": {"ensaio.server": f"{DOMINIO}:53 {{\n  hosts {{\n    {ip(NOS[0], PUBLICA)} {DOMINIO}\n  }}\n}}\n"},
    }))
    kubectl("-n", "kube-system", "rollout", "restart", "deploy/coredns")
    # O servidor ACME e novo em cada corrida: a conta e os pedidos da anterior nao valem nele.
    kubectl("-n", espaco, "delete", "certificate,certificaterequest,order,challenge", "--all",
            "--ignore-not-found", falha=False)
    kubectl("-n", espaco, "delete", "secret", "entrada-tls", "--ignore-not-found", falha=False)
    kubectl("-n", "cert-manager", "delete", "secret", "kamba-acme-conta", "--ignore-not-found", falha=False)
    kubectl("-n", "cert-manager", "rollout", "restart", "deploy/cert-manager", falha=False)
    configurar(NOS[0], dominio=True)
    exigir(aplicar(NOS[0], pasta) > 0, "o primeiro recebe o dominio")
    raiz = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c",
                  "import ssl,urllib.request as u; c=ssl._create_unverified_context(); "
                  f"print(u.urlopen('https://{fixo}:15000/roots/0',context=c).read().decode())")
    comando = f"cat > /raiz.pem; openssl s_client -verify_return_error -CAfile /raiz.pem -connect {DOMINIO}:443 " \
              f"-servername {DOMINIO} < /dev/null > /saida 2>&1; echo codigo=$?"

    def cadeia() -> bool:
        return docker("run", "--rm", "-i", "--network", PUBLICA, IMAGEM, "sh", "-c", comando,
                      entrada=raiz + "\n").endswith("codigo=0")

    esperar("cert-manager pronto", lambda: kubectl(
        "-n", "cert-manager", "get", "deploy", "-o", "jsonpath={.items[*].status.readyReplicas}", falha=False) == "1 1 1",
        900)
    esperar("o certificado emitido pelo cert-manager, por HTTP-01", lambda: kubectl(
        "-n", espaco, "get", "certificate", "entrada-tls", "-o",
        "jsonpath={.status.conditions[?(@.type=='Ready')].status}", falha=False) == "True", 600)
    esperar("openssl s_client -verify_return_error sai com 0 (CA do ensaio)", cadeia, 240)
    exigir(not docker("run", "--rm", "-i", "--network", PUBLICA, IMAGEM, "sh", "-c",
                      comando.replace("-CAfile /raiz.pem", ""), entrada=raiz).endswith("codigo=0"),
           "sem a CA do ensaio a mesma prova falha")
    pedido = (
        "import ssl,socket,urllib.request as u\n"
        "c=ssl.create_default_context(cafile='/raiz.pem')\n"
        f"r=u.Request('https://{DOMINIO}/x?y',headers={{'X-Forwarded-For':'192.0.2.9'}})\n"
        f"print(u.urlopen(r,context=c).read().decode()+'|'+socket.gethostbyname(socket.gethostname()))"
    )
    resposta = docker("run", "--rm", "-i", "--network", PUBLICA, IMAGEM, "sh", "-c",
                      f'cat > /raiz.pem; python -c "{pedido}"', entrada=raiz + "\n").split("|")
    exigir(resposta[0] == resposta[2], "a borda ve o endereco verdadeiro do cliente, e nao o que ele diz")
    exigir(resposta[1] == "https", "a borda ve o esquema https")
    return raiz


#: Um pedido novo de 50 em 50 ms, cada um com a sua ligacao e com a cadeia conferida. No fim diz os que falharam, e quando.
SONDA = f"""
import ssl, sys, time, urllib.request as u
c = ssl.create_default_context(cafile='/raiz.pem')
feitos, falhas, inicio = 0, [], time.time()
while not __import__('os').path.exists('/parar'):
    t = time.time(); feitos += 1
    try: u.urlopen('https://{DOMINIO}/x', context=c, timeout=5).read()
    except Exception as e: falhas.append((t, time.time(), str(e)[:60]))
    time.sleep(0.05)
print(feitos, len(falhas), round(falhas[-1][1] - falhas[0][0], 1) if falhas else 0, sorted({{f[2] for f in falhas}}))
"""


def com_pedidos(raiz: str, o_que: str, fazer) -> None:
    """Mede de fora o que um cliente veria enquanto `fazer` corre. Diz os numeros; nao os julga."""
    docker("rm", "-f", "kam271-sonda", falha=False)
    docker("run", "-d", "-i", "--name", "kam271-sonda", "--network", PUBLICA, IMAGEM, "sleep", "infinity")
    no("kam271-sonda", "sh", "-c", "cat > /raiz.pem", entrada=raiz + "\n")
    no("kam271-sonda", "sh", "-c", "cat > /sonda.py", entrada=SONDA)
    with subprocess.Popen(["docker", "exec", "kam271-sonda", "python", "/sonda.py"], stdout=subprocess.PIPE, text=True) as sonda:
        try:
            time.sleep(3)
            fazer()
            time.sleep(3)
        finally:
            no("kam271-sonda", "touch", "/parar")
        print(f"  medido: {o_que}: pedidos, falhados, segundos entre o primeiro e o ultimo, causas: {sonda.stdout.read().strip()}", flush=True)
    docker("rm", "-f", "kam271-sonda")


def pode(verbo: str, recurso: str, espaco: str) -> bool:
    """O que a API responde a conta do Traefik."""
    return kubectl("auth", "can-i", verbo, recurso, "-n", espaco, "--as=system:serviceaccount:kube-system:traefik",
                   "--as-group=system:serviceaccounts", "--as-group=system:serviceaccounts:kube-system",
                   "--as-group=system:authenticated", falha=False) == "yes"


def servido() -> str:
    """A impressao do certificado que o dominio da, lida no no."""
    return no(NOS[0], "sh", "-c", f"openssl s_client -connect {ip(NOS[0], PRIVADA)}:443 -servername {DOMINIO} < /dev/null 2>/dev/null "
              "| openssl x509 -noout -fingerprint -sha256", falha=False)


def passagem() -> None:
    """KAM-581: um servidor com a rota no espaco da pilha passa ao espaco da entrada, volta atras, e torna a passar."""
    if docker("ps", "-aq", "--filter", f"name=^{NOS[0]}$"):
        docker("rm", "-f", NOS[0])
        docker("volume", "rm", NOS[0])
    criar_no(NOS[0])
    with tempfile.TemporaryDirectory() as pasta:
        arquivo = subprocess.run(["git", "archive", ANTES_DO_KAM_581, "infra/k3s/instalacao"], cwd=RAIZ, check=True, capture_output=True)
        subprocess.run(["tar", "-x", "-C", pasta], input=arquivo.stdout, check=True)
        docker("cp", f"{pasta}/infra/k3s/instalacao/.", f"{NOS[0]}:/antes")
    configurar(NOS[0])
    exigir(aplicar(NOS[0], "/antes") > 0, "a instalacao de antes")
    raiz = entrada("/antes", "kamba-staging")
    exigir(pode("list", "secrets", "kamba-staging"), "controlo: antes, a conta do Traefik le os Secrets da pilha")
    # O que ha na pilha e nao pode desaparecer com a troca dos manifestos.
    kubectl("-n", "kamba-staging", "create", "configmap", "canario", "--from-literal=ficou=sim")
    pilha = kubectl("get", "namespace", "kamba-staging", "-o", "jsonpath={.metadata.uid}")
    antes = servido()

    def conferir(o_que: str) -> None:
        exigir(kubectl("get", "namespace", "kamba-staging", "-o", "jsonpath={.metadata.uid}") == pilha
               and kubectl("-n", "kamba-staging", "get", "configmap", "canario", "-o", "jsonpath={.data.ficou}") == "sim",
               f"{o_que}: a pilha esta inteira")

    def cortada(pasta: str, com: str) -> None:
        corrida = subprocess.run(
            ["docker", "exec", NOS[0], "bash", f"{pasta}/instalar.sh", "--ambiente", "staging", "--config", "/no.env",
             "--artefactos", "/artefactos"], capture_output=True, text=True)
        exigir(corrida.returncode != 0 and com in corrida.stderr + corrida.stdout, f"pára, e diz: {com}")

    # O endereco fixo ja tomado: o certificado ficava bom e nao se chegava a borda.
    kubectl("-n", "default", "create", "service", "clusterip", "tomado", "--clusterip=10.43.0.81", "--tcp=80:80")
    com_pedidos(raiz, "o endereco tomado", lambda: cortada("/instalacao", "o Service entrada nao chega ao proxy-tls"))
    exigir(servido() == antes and pode("list", "secrets", "kamba-staging"), "a rota antiga serve, e nada mudou no Traefik")
    kubectl("-n", "default", "delete", "service", "tomado")
    # O k3s volta sozinho ao ficheiro que nao conseguiu aplicar, com esperas que crescem.
    esperar("o k3s cria o Service que faltava", lambda: kubectl("-n", "kamba-staging", "get", "service", "entrada", "-o", "name", falha=False) != "", 300)

    com_pedidos(raiz, "a passagem", lambda: exigir(aplicar(NOS[0]) > 0, "a passagem ao espaco da entrada"))
    conferir("passada a entrada")
    exigir(servido() == antes, "o certificado servido e o mesmo: nao se pediu outro")
    for verbo in ("get", "list", "watch"):
        exigir(not pode(verbo, "secrets", "kamba-staging"), f"a conta do Traefik nao faz {verbo} aos Secrets da pilha")
        exigir(not pode(verbo, "secrets", "cert-manager"), f"nem aos do cert-manager ({verbo})")
    exigir(pode("list", "secrets", "kamba-entrada"), "controlo: le os do espaco da entrada")
    exigir(kubectl("-n", "kamba-entrada", "get", "secrets", "-o", "name") == "secret/entrada-tls",
           "no espaco da entrada so esta o certificado")
    exigir(kubectl("-n", "kamba-staging", "get", "ingress", "-o", "name") == "", "a rota antiga saiu")
    exigir(aplicar(NOS[0]) == 0, "a segunda corrida nao muda nada")

    traefik = kubectl("-n", "kube-system", "get", "pod", "-l", "app.kubernetes.io/name=traefik", "-o", "jsonpath={.items[*].metadata.uid}")

    def renovar() -> None:
        # O que o `cmctl renew` faz: a condicao `Issuing` no estado do certificado.
        kubectl("-n", "kamba-entrada", "patch", "certificate", "entrada-tls", "--subresource=status", "--type=merge", "-p", json.dumps(
            {"status": {"conditions": [{"type": "Issuing", "status": "True", "reason": "ManuallyTriggered", "message": "ensaio",
                                        "lastTransitionTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]}}))
        esperar("o certificado renovado e servido", lambda: servido() not in ("", antes), 300)

    com_pedidos(raiz, "a renovacao", renovar)
    exigir(kubectl("-n", "kube-system", "get", "pod", "-l", "app.kubernetes.io/name=traefik", "-o", "jsonpath={.items[*].metadata.uid}")
           == traefik, "o Traefik nao reiniciou")

    def voltar() -> None:
        exigir(aplicar(NOS[0], "/antes") > 0, "a volta atras, com o guiao de antes")
        esperar("o dominio responde outra vez pelo espaco da pilha", lambda: servido() == antes, 180)

    com_pedidos(raiz, "a volta atras", voltar)
    conferir("voltada atras")
    # Cortada no pior sitio: com a rota nova a servir e a antiga meio apagada.
    no(NOS[0], "sh", "-c", r"cp -r /instalacao /cortada; sed -i 's/^  rm -f \$M\/kamba-rota.yaml$/&; falhar cortada-aqui/' /cortada/instalar.sh")
    com_pedidos(raiz, "a segunda passagem, cortada a limpar", lambda: cortada("/cortada", "cortada-aqui"))
    com_pedidos(raiz, "a limpeza retomada", lambda: exigir(aplicar(NOS[0]) > 0, "corre outra vez e acaba"))
    exigir(kubectl("-n", "kamba-staging", "get", "ingress", "-o", "name") == "", "a rota antiga saiu, depois de cortada")
    exigir(aplicar(NOS[0]) == 0, "e a seguir nada muda")
    conferir("passada outra vez")
    exigir(not pode("list", "secrets", "kamba-staging"), "e a conta do Traefik deixa outra vez de ler a pilha")


VARRER = (
    "import socket,sys,concurrent.futures as f\n"
    "def p(n):\n"
    "    s=socket.socket(); s.settimeout(1.0)\n"
    "    try: return n if s.connect_ex((sys.argv[1],n))==0 else None\n"
    "    finally: s.close()\n"
    "with f.ThreadPoolExecutor(800) as e: print(sorted(x for x in e.map(p,range(1,65536)) if x))"
)


def varrimento() -> None:
    """Todas as portas TCP, da rede que faz de Internet. Com um NodePort e o SSH a escuta, para doer."""
    kubectl("create", "namespace", "kam271", falha=False)
    kubectl("-n", "kam271", "create", "service", "nodeport", "isca", "--tcp=80:80", "--node-port=30080", falha=False)
    for nome in NOS:
        no(nome, "sh", "-c", "python3 -m http.server 2222 >/dev/null 2>&1 &")
    for nome in NOS:
        lido = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c", VARRER, ip(nome, PUBLICA))
        aprovadas = [80, 443] if nome == NOS[0] else []
        exigir(lido == str(aprovadas), f"{nome}: da Internet do ensaio so respondem {aprovadas}")
    dentro = docker("run", "--rm", "--network", PRIVADA, IMAGEM, "python", "-c", VARRER, ip(NOS[0], PRIVADA))
    exigir("6443" in dentro and "2222" in dentro and "5000" in dentro,
           "controlo: pela rede privada as mesmas portas respondem")
    no(NOS[2], "nft", "insert", "rule", "inet", "kamba_k3s", "entrada_publica", "accept")
    exigir(aplicar(NOS[2]) == 1, "uma regra metida a mao repoe-se, e so ela conta")
    lido = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c", VARRER, ip(NOS[2], PUBLICA))
    exigir(lido == "[]", "reposta, nada responde da Internet do ensaio")
    no(NOS[1], "systemctl", "stop", "k3s")
    no(NOS[1], "nft", "delete", "table", "inet", "kamba_k3s")
    sem = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c", VARRER, ip(NOS[1], PUBLICA))
    exigir("2222" in sem, "controlo: sem as regras, a isca responde da Internet do ensaio")
    exigir(aplicar(NOS[1]) > 0, "o instalador repoe as regras apagadas e o k3s parado")
    de_novo = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c", VARRER, ip(NOS[1], PUBLICA))
    exigir(de_novo == "[]", "reposto, nada responde da Internet do ensaio")


def reinstalar() -> None:
    """Um no perde-se por inteiro e volta a instalar-se pelo mesmo procedimento."""
    docker("rm", "-f", NOS[2])
    docker("volume", "rm", NOS[2])
    kubectl("delete", "node", NOS[2], "--timeout=120s")
    criar_no(NOS[2])
    configurar(NOS[2])
    levar_juncao(NOS[2])
    exigir(aplicar(NOS[2]) > 0, "o no novo instala-se")
    esperar("tres nos prontos outra vez", lambda: kubectl("get", "nodes", "--no-headers").count(" Ready ") == 3)
    exigir(psql(NOS[0], "select v from ficou") == NOS[0], "os dados dos outros nos la estao")


SOLO = "kam271-solo"


def um_so() -> None:
    """Um servidor so, sem rede privada (KAMBA_NOS=1): instala, repete, e so a entrada responde."""
    docker("rm", "-f", SOLO, falha=False)
    docker("volume", "rm", SOLO, falha=False)
    docker(
        "run", "-d", "--name", SOLO, "--hostname", SOLO, "--privileged", "--cgroupns", "private",
        "--network", PUBLICA, "--tmpfs", "/run", "--tmpfs", "/tmp",
        "-v", f"{SOLO}:/var/lib/rancher", "-v", f"{ARTEFACTOS}:/artefactos:ro", "-v", "/lib/modules:/lib/modules:ro", NO,
    )
    docker("cp", f"{INSTALACAO}/.", f"{SOLO}:/instalacao")
    no(SOLO, "sh", "-c", "mkdir -p /etc/kamba; echo KAMBA_ENV=staging > /etc/kamba/ambiente")
    no(SOLO, "mkdir", "-p", "/etc/rancher/k3s/config.yaml.d")
    no(SOLO, "sh", "-c", "cat > /etc/rancher/k3s/config.yaml.d/ensaio.yaml", entrada=json.dumps({
        "etcd-arg": ["unsafe-no-fsync=true", "heartbeat-interval=500", "election-timeout=5000"]}))
    esperar(f"systemd de pe em {SOLO}", lambda: no(SOLO, "systemctl", "is-system-running", falha=False)
            in ("running", "degraded"), 60)
    publica = interface(SOLO, PUBLICA)
    linhas = {
        "KAMBA_ENV": "staging", "KAMBA_PAPEL": "primeiro", "KAMBA_NO_NOME": SOLO, "KAMBA_NOS": "1",
        "KAMBA_IP_PRIVADO": ip(SOLO, PUBLICA), "KAMBA_IF_PRIVADA": publica, "KAMBA_PRIMEIRO_IP": ip(SOLO, PUBLICA),
        "KAMBA_IFS_PUBLICAS": publica, "KAMBA_PORTAS_PUBLICAS": "443", "KAMBA_ENTRADA": "sim",
        "KAMBA_PORTA_DA_ENTRADA": "443",
    }
    no(SOLO, "sh", "-c", "cat > /no.env", entrada="".join(f"{k}={v}\n" for k, v in linhas.items()))
    instalar_solo = ["bash", "/instalacao/instalar.sh", "--ambiente", "staging", "--config", "/no.env",
                     "--artefactos", "/artefactos"]
    exigir(no(SOLO, *instalar_solo).splitlines()[-1].endswith("mudancas=0") is False, "um so no instala-se")
    exigir(no(SOLO, *instalar_solo).splitlines()[-1].endswith("mudancas=0"), "a segunda corrida nao muda nada")
    esperar("o registo do no so de pe", lambda: no(SOLO, *KUBECTL, "-n", "kamba-registo", "get", "deploy/registo",
                                                 "-o", "jsonpath={.status.readyReplicas}", falha=False) == "1", 600)
    lido = docker("run", "--rm", "--network", PUBLICA, IMAGEM, "python", "-c", VARRER, ip(SOLO, PUBLICA))
    exigir(lido == "[443]", f"da Internet do ensaio so responde a entrada ({lido})")
    dentro = no(SOLO, "python3", "-c", VARRER, ip(SOLO, PUBLICA))
    exigir("6443" in dentro and "5000" in dentro, "controlo: de dentro do no, no endereco dele, a API e o registo respondem")


def limpar() -> None:
    for filtro, apagar in (
        (("ps", "-aq", "--filter", "name=^kam271-"), ("rm", "-f")),
        (("volume", "ls", "-q", "--filter", "name=^kam271-"), ("volume", "rm")),
        (("network", "ls", "-q", "--filter", "name=^kam271-"), ("network", "rm")),
    ):
        ids = docker(*filtro).split()
        if ids:
            docker(*apagar, *ids)
    docker("image", "rm", "-f", NO, falha=False)


PASSOS = {
    f.__name__: f
    for f in (
        preparar, recusar, instalar, repetir, interrompida, cifra, volumes, registo, entrada, varrimento, reinstalar,
        um_so, passagem, limpar,
    )
}


def main(argv: list[str]) -> int:
    for nome in argv or list(PASSOS):
        print(f"== {nome}", flush=True)
        try:
            PASSOS[nome]()
        except FalhouError as erro:
            print(f"FALHOU: {erro}", file=sys.stderr)
            return 1
    print("ensaio verde")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
