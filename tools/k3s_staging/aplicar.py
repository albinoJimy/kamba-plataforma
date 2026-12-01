"""Prepara a base e aplica a pilha num cluster (KAM-272).

    doppler run -- python -m k3s_staging --root .. aplicar --ambiente staging --kubeconfig F
    python -m k3s_staging --root .. aplicar --ambiente staging --kubeconfig F --env-file E

Antes de falar com o cluster: o ambiente tem de ser `staging`, dito no argumento **e**
sem que os valores digam outro; os dados tem de ser sinteticos; o `--kubeconfig` e
sempre explicito, e nunca o da maquina; cada imagem nossa tem de vir por *digest* do
ficheiro que o comando das imagens escreve (KAM-271); e todas as variaveis que o compose
exige tem de la estar. Qualquer falha recusa com 2, e nada se aplicou.

Depois, por esta ordem, e o primeiro que falha para tudo:

    1. o espaco, as politicas de rede, os ficheiros, os segredos e o resolvedor;
    2. os que guardam estado (`postgres`, `queue`, `seaweedfs`), ate responderem a sonda;
    3. os passos da base do `db/preparar_staging.py`, os mesmos e pela mesma ordem, cada
       um num `Job` ou dentro do Pod de quem guarda os dados;
    4. a marca `base-preparada`, e o resto da pilha.

Um Pod que abre a base monta essa marca, e o cluster nao o arranca sem ela: um
passo que falha apaga-a, e a falha vale tambem para quem aplicar os manifestos a mao.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from compose_prod import segredos

from . import fonte, gerar, lint

IMAGENS = "infra/k3s/imagens.local.json"
DB = "db/Dockerfile"
AMBIENTE = "staging"
GESTOR = "kamba-staging"
_POR_DIGEST = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")


class Recusado(ValueError):
    """Nao se aplica, e diz-se porque. Nunca leva um valor do ambiente."""


class Falhou(RuntimeError):
    """O cluster nao fez o que se lhe pediu. A saida fica a parte: pode levar valores."""

    def __init__(self, mensagem: str, saida: str = "") -> None:
        super().__init__(mensagem)
        self.saida = saida


def argumentos(analisador: argparse.ArgumentParser) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--kubeconfig", type=Path, required=True)
    analisador.add_argument("--env-file", type=Path, help="sem ele, os valores sao os do ambiente deste processo")
    analisador.add_argument("--imagens", type=Path, help=f"por omissao, {IMAGENS}")
    analisador.add_argument("--espera", type=int, default=900, help="segundos por cada servico a ficar pronto")


# --------------------------------------------------------------- as recusas


def exigir_staging(pedido: str, valores: dict[str, str]) -> None:
    if pedido != AMBIENTE:
        raise Recusado(f"o ambiente `{pedido}` nao se aplica aqui: so `{AMBIENTE}`")
    for nome in ("KAMBA_ENV", "KAMBA_AMBIENTE"):
        if valores.get(nome, "") not in ("", AMBIENTE):
            raise Recusado(f"`{nome}` diz `{valores[nome]}`, e aqui so se aplica `{AMBIENTE}`")
    if valores.get("KAMBA_DATA_CLASS", "") not in ("", "synthetic"):
        raise Recusado("`KAMBA_DATA_CLASS` nao e `synthetic`: este ambiente nunca tem dados reais")


def ler_imagens(raiz: Path, caminho: Path | None, servicos: Iterable[fonte.Servico]) -> dict[str, str]:
    ficheiro = caminho or raiz / IMAGENS
    if not ficheiro.is_file():
        raise Recusado(f"falta {ficheiro.name}: e o comando das imagens (KAM-271) que o escreve")
    try:
        dados = json.loads(ficheiro.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise Recusado(f"{ficheiro.name}: nao e JSON") from None
    for origem in sorted({s.dockerfile for s in servicos if s.dockerfile} | {DB}):
        if not isinstance(dados.get(origem), str) or not _POR_DIGEST.fullmatch(dados[origem]):
            raise Recusado(f"{ficheiro.name}: `{origem}` sem imagem por digest")
    return dados


def exigidas_em_prod(raiz: Path) -> set[tuple[str, str]]:
    """(servico, variavel) que o compose de `prod` exige: linha (v) do ADR-L013."""
    leitor = fonte.Leitor(raiz, fonte.PROD)
    return {
        (nome, chave)
        for nome, (_, chaves) in leitor.compose.servicos.items()
        for bloco in ("environment", segredos.CHAVE)
        for chave, no in leitor.mapa(chaves, bloco).items()
        if re.fullmatch(r"\$\{\w+:\?.*\}", leitor.escalar(no))
    }


def textos_dos_segredos(raiz: Path, servicos: dict[str, fonte.Servico], valores: dict[str, str]) -> dict[str, str]:
    """{servico: o texto do ficheiro que o lancador carrega}."""
    exigidas = exigidas_em_prod(raiz)
    textos = {}
    for nome, servico in servicos.items():
        if not servico.com_lancador:
            continue
        do_servico = {}
        for chave, modelo in servico.do_deploy.items():
            try:
                valor = segredos.interpolar(modelo, valores)
            except segredos.ConfiguracaoInvalida as erro:
                raise Recusado(f"{nome}: {erro}") from None
            if not valor and (nome, chave) in exigidas:
                raise Recusado(f"{nome}: `{chave}` em falta: o manifesto toma o valor de `prod`, que a exige")
            do_servico[chave] = valor
        textos[nome] = segredos.conteudo(do_servico)
    return textos


# -------------------------------------------------------------- os objectos


def _configuracao(nome: str, dados: dict[str, str]) -> dict:
    return {
        "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": nome, "namespace": gerar.ESPACO}, "data": dados,
    }


def _segredo(nome: str, texto: str) -> dict:
    return {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": nome, "namespace": gerar.ESPACO},
        "data": {"segredos.env": base64.b64encode(texto.encode()).decode()},
    }


def configuracoes(raiz: Path, servicos: dict[str, fonte.Servico]) -> dict[str, dict]:
    """{nome: ConfigMap} com os ficheiros do repositorio."""

    def texto(caminho: str) -> str:
        return (raiz / caminho).read_text(encoding="utf-8")

    resultado = {
        "lancador": _configuracao("lancador", {"lancador.sh": texto(gerar.LANCADOR)}),
        f"{gerar.DNS}-ficheiros": _configuracao(f"{gerar.DNS}-ficheiros", {"Corefile": gerar.COREFILE}),
    }
    for nome, servico in servicos.items():
        dados = {k: texto(c) for _, chaves, _, _ in gerar.ficheiros_de(raiz, servico) for k, c in chaves.items()}
        if dados:
            resultado[f"{nome}-ficheiros"] = _configuracao(f"{nome}-ficheiros", dados)
    return resultado


def resumo(*partes: object) -> str:
    """Muda quando um ficheiro ou um segredo muda, e o Pod troca-se."""
    return hashlib.sha256(json.dumps(partes, sort_keys=True).encode()).hexdigest()[:16]


def nomes(resolvedor: str) -> dict:
    return {
        "nameservers": [resolvedor],
        "options": [{"name": "ndots", "value": "1"}],
        "searches": [f"{gerar.ESPACO}.svc.cluster.local"],
    }


def completar(objecto: dict, imagens: dict[str, str], resolvedor: str, marcas: dict[str, str]) -> dict:
    """O manifesto versionado, com o que nao se versiona."""
    if objecto["kind"] != "Deployment" or objecto["metadata"]["name"] == gerar.DNS:
        return objecto
    objecto = json.loads(json.dumps(objecto))
    modelo = objecto["spec"]["template"]
    origem = objecto["metadata"].get("annotations", {}).get(gerar.ORIGEM)
    if origem:
        modelo["spec"]["containers"][0]["image"] = imagens[origem]
    modelo["metadata"]["annotations"] = {"kamba/resumo": marcas[objecto["metadata"]["name"]]}
    if modelo["spec"]["dnsPolicy"] == "None":
        modelo["spec"]["dnsConfig"] = nomes(resolvedor)
    return objecto


# ---------------------------------------------------------------- o cluster


class Cluster:
    """O `kubectl`, sempre com o ficheiro que lhe deram e o espaco desta pilha."""

    def __init__(self, kubeconfig: Path, espera: int) -> None:
        if not kubeconfig.is_file():
            raise Recusado("o ficheiro do --kubeconfig nao existe")
        self.kubeconfig = kubeconfig.resolve()
        self.espera = espera

    def correr(self, *args: str, entrada: str | None = None, tempo: float = 1800) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["kubectl", "--kubeconfig", str(self.kubeconfig), "-n", gerar.ESPACO, *args],
            input=entrada, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=tempo,
        )

    def exigir(self, *args: str, **opcoes) -> str:
        try:
            r = self.correr(*args, **opcoes)
        except subprocess.TimeoutExpired:
            raise Falhou(f"kubectl {args[0]} passou do tempo") from None
        if r.returncode != 0:
            raise Falhou(f"kubectl {args[0]} saiu com {r.returncode}", r.stdout + r.stderr)
        return r.stdout

    def aplicar(self, objectos: list[dict]) -> None:
        # Do lado do servidor: a outra forma guarda uma copia do Secret numa anotacao. E a
        # lista vai pela entrada: nenhum valor passa por um argumento nem por um ficheiro.
        self.exigir(
            "apply", "--server-side", "--field-manager", GESTOR, "--force-conflicts", "-f", "-",
            entrada=json.dumps({"apiVersion": "v1", "kind": "List", "items": objectos}),
        )
        print("aplicado: " + " ".join(f"{o['kind']}/{o['metadata']['name']}" for o in objectos))

    def prontos(self, implantacoes: Iterable[str]) -> None:
        for nome in implantacoes:
            self.exigir("rollout", "status", f"deployment/{nome}", f"--timeout={self.espera}s", tempo=self.espera + 60)


# ------------------------------------------------------- os passos da base


def trabalho(nome: str, imagem: str, comando: list[str], resolvedor: str, dono: tuple[int, int],
             memoria: list[tuple[str, str]], redes: tuple[str, ...], recursos: dict) -> dict:
    """Um passo unico, com o mesmo endurecimento dos servicos."""
    pares = [gerar.memoria(f"memoria-{i}", c, t) for i, (c, t) in enumerate(memoria)]
    pares.append(gerar.montagem_dos_segredos(nome))
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": nome, "namespace": gerar.ESPACO, "labels": {gerar.NOME: nome}},
        "spec": {
            # Um passo que falha para a preparacao: quem repete e quem a corre.
            "backoffLimit": 0,
            "template": {
                "metadata": {"labels": gerar.etiquetas(nome, redes, False)},
                "spec": {
                    "automountServiceAccountToken": False,
                    "containers": [{
                        "name": nome, "image": imagem, "imagePullPolicy": "IfNotPresent",
                        "command": list(fonte.LANCADOR), "args": comando, "resources": recursos,
                        "securityContext": gerar.endurecimento(*dono),
                        "volumeMounts": [m for _, m in pares],
                    }],
                    "dnsConfig": nomes(resolvedor), "dnsPolicy": "None", "enableServiceLinks": False,
                    "restartPolicy": "Never", "securityContext": gerar.do_pod(dono[1]),
                    "volumes": [v for v, _ in pares],
                },
            },
        },
    }


def preparar_staging(raiz: Path):
    """O modulo dos passos, que vive em `db/`."""
    sys.path.insert(0, str(raiz / "db"))
    try:
        import preparar_staging as modulo
    finally:
        sys.path.remove(str(raiz / "db"))
    return modulo


class PilhaDoCluster:
    """A porta que os passos do `db/preparar_staging.py` usam, sobre o cluster.

    Os passos sao os de la, sem copia: pedem um comando na imagem da base, um comando
    na imagem de um servico, ou um comando dentro do Pod de quem guarda os dados. Uma
    forma do `compose` que aqui nao se traduza levanta.
    """

    def __init__(self, cluster: Cluster, passo, valores: dict[str, str], imagens: dict[str, str],
                 servicos: dict[str, fonte.Servico], resolvedor: str, intervalo: float = 2) -> None:
        self.cluster = cluster
        self.passo = passo
        self.valores = valores
        self.imagens = imagens
        self.servicos = servicos
        self.resolvedor = resolvedor
        self.intervalo = intervalo
        self.feitos = 0

    def compose(self, *args: str) -> list[str]:
        return [x for x in args if x not in self.passo.PERFIL_DO_STO]

    def exigir(self, comando: list[str]) -> str:
        if comando[:2] == ["exec", "-T"]:
            return self._cluster("exec", f"deployment/{comando[2]}", "--", *comando[3:])
        if comando[:4] == ["run", "--rm", "--no-deps", "-T"]:
            return self._no_servico(self.servicos[comando[4]], comando[5:])
        if comando[:4] == ["ps", "-q", "--status", "running"]:
            return self._cluster("get", "pods", "-l", f"{gerar.NOME}={comando[4]}", "-o", "name",
                                 "--field-selector=status.phase=Running")
        raise self.passo.Falha(f"o passo pede uma forma que o cluster nao traduz: {comando[0]}")

    def na_base(self, pedidas: tuple[str, ...], *comando: str) -> str:
        em_falta = [n for n in pedidas if not self.valores.get(n)]
        if em_falta:
            raise self.passo.Falha("faltam no ambiente: " + ", ".join(em_falta))
        uid = segredos.UID_POR_NOME["nobody"]
        return self._trabalho(
            self.imagens[DB], list(comando), (uid, uid), [("/tmp", "64Mi")], ("data",), gerar.recursos(1024, "1.0"),
            {n: self.valores[n] for n in pedidas} | {"KAMBA_DB_HOST": "postgres", "KAMBA_DB_PORT": "5432"},
        )

    def _no_servico(self, s: fonte.Servico, comando: list[str]) -> str:
        return self._trabalho(
            s.imagem or self.imagens[s.dockerfile or ""], [*s.entrada[len(fonte.LANCADOR):], *comando], (s.uid, s.gid),
            [(c, t or "64Mi") for c, t in s.tmpfs], s.redes, gerar.recursos(s.memoria_mib, s.cpus),
            {k: segredos.interpolar(v, self.valores) for k, v in s.do_deploy.items()} | s.literais,
        )

    def _trabalho(self, imagem: str, comando: list[str], dono: tuple[int, int], memoria: list[tuple[str, str]],
                  redes: tuple[str, ...], recursos: dict, ambiente: dict[str, str]) -> str:
        self.feitos += 1
        nome = f"passo-{self.feitos}"
        objecto = trabalho(nome, imagem, comando, self.resolvedor, dono, memoria, redes, recursos)
        # Um Job nao se altera: o da corrida anterior sai, e o mesmo passo corre outra vez.
        self._cluster("delete", "job", nome, "--ignore-not-found", "--wait=true")
        try:
            self.cluster.aplicar([_segredo(f"{nome}-segredos", segredos.conteudo(ambiente)), objecto])
            return self._esperar(nome)
        except Falhou as erro:
            raise self.passo.Falha(f"{erro}\n{self.sem_valores(erro.saida)[-1500:]}") from None
        finally:
            self.cluster.correr("delete", "secret", f"{nome}-segredos", "--ignore-not-found")

    def _esperar(self, nome: str, tempo: float = 3600) -> str:
        fim = time.monotonic() + tempo
        while time.monotonic() < fim:
            estado = json.loads(self.cluster.exigir("get", "job", nome, "-o", "json")).get("status", {})
            if estado.get("succeeded"):
                return self.cluster.exigir("logs", f"job/{nome}")
            if estado.get("failed"):
                registo = self.cluster.correr("logs", f"job/{nome}")
                raise Falhou("o trabalho falhou", registo.stdout + registo.stderr)
            time.sleep(self.intervalo)
        raise Falhou("o trabalho passou do tempo")

    def _cluster(self, *args: str) -> str:
        try:
            return self.cluster.exigir(*args)
        except Falhou as erro:
            raise self.passo.Falha(f"{erro}\n{self.sem_valores(erro.saida)[-1500:]}") from None

    def sem_valores(self, texto: str) -> str:
        """O texto sem os valores: um erro do Rails pode repetir um URL."""
        for valor in sorted(set(self.valores.values()), key=len, reverse=True):
            if len(valor) >= 8:
                texto = texto.replace(valor, "***")
        return texto


# ------------------------------------------------------------------- correr


def ler_valores(raiz: Path, ficheiro: Path | None) -> dict[str, str]:
    if ficheiro is None:
        return dict(os.environ)
    passo = preparar_staging(raiz)
    try:
        return passo.ler_ambiente(ficheiro.read_text(encoding="utf-8"), os.environ)
    except (passo.AmbienteRecusado, passo.gerar.ConfiguracaoInvalida, OSError) as erro:
        raise Recusado(f"o ficheiro de ambiente nao serve: {erro}") from None


def correr(raiz: Path, opcoes: argparse.Namespace, cluster_de: Callable[..., Cluster] = Cluster) -> int:
    exigir_staging(opcoes.ambiente, dict(os.environ))
    valores = ler_valores(raiz, opcoes.env_file)
    exigir_staging(opcoes.ambiente, valores)
    servicos = fonte.ler(raiz)
    imagens = ler_imagens(raiz, opcoes.imagens, servicos.values())
    textos = textos_dos_segredos(raiz, servicos, valores)
    mapas = configuracoes(raiz, servicos)
    divergentes = gerar.gerar(raiz, escrever=False)
    if divergentes:
        raise Recusado("os manifestos versionados nao sao os gerados: " + ", ".join(divergentes))
    objectos = lint.ler(raiz)
    cluster = cluster_de(opcoes.kubeconfig, opcoes.espera)
    try:
        return _aplicar(raiz, cluster, objectos, servicos, imagens, textos, mapas, valores)
    except Falhou as erro:
        print(f"k3s_staging: {erro}", file=sys.stderr)
        return 1


def _aplicar(raiz: Path, cluster: Cluster, objectos: lint.Objectos, servicos: dict[str, fonte.Servico],
             imagens: dict[str, str], textos: dict[str, str], mapas: dict[str, dict], valores: dict[str, str]) -> int:
    for ficheiro in ("00-espaco.yaml", "10-rede.yaml"):
        cluster.aplicar(objectos[ficheiro])
    cluster.aplicar([*mapas.values(), *(_segredo(f"{n}-segredos", t) for n, t in textos.items())])
    cluster.aplicar(objectos["20-dns.yaml"])
    cluster.prontos([gerar.DNS])
    resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
    marcas = {
        n: resumo(textos.get(n), mapas["lancador"]["data"], mapas.get(f"{n}-ficheiros", {}).get("data"))
        for n in servicos
    }

    def dos(quais: Iterable[str]) -> list[dict]:
        return [completar(o, imagens, resolvedor, marcas) for n in quais for o in objectos[f"{n}.yaml"]]

    cluster.aplicar(dos(gerar.ESTADO))
    cluster.prontos(gerar.ESTADO)
    passo = preparar_staging(raiz)
    if passo.preparar(PilhaDoCluster(cluster, passo, valores, imagens, servicos, resolvedor)) != 0:
        cluster.exigir("delete", "configmap", gerar.MARCA, "--ignore-not-found")
        return 1
    cluster.aplicar([_configuracao(gerar.MARCA, {"passos": " ".join(passo.PASSOS)})])
    resto = [n for n in servicos if n not in gerar.ESTADO]
    cluster.aplicar(dos(resto))
    cluster.prontos(resto)
    print(f"k3s_staging: {len(servicos)} servicos prontos")
    return 0
