"""Prepara a base e aplica a pilha num cluster (KAM-272, KAM-294).

    python -m k3s_staging --root .. segredos --ambiente staging --ssh root@<no> --chave F --pais XX
    python -m k3s_staging --root .. aplicar --ambiente staging --kubeconfig F --contexto C

Antes de falar com o cluster: o ambiente tem de ser `staging`, dito no argumento **e**
sem que o processo diga outro; os dados tem de ser sinteticos; o `--kubeconfig` e
um ficheiro proprio, com o contexto pelo nome, e nunca o da maquina; e cada imagem nossa tem de vir
por *digest* do ficheiro que o comando das imagens escreve (KAM-271), construidas de um commit que
ja esta em `publico/main`, com o `HEAD` tambem la e a arvore limpa (KAM-350); na arvore da imagem de
release, sem git, as do `release.json` atestado (`exigir_da_release`). Qualquer falha recusa com 2, e
nada se aplicou. A primeira coisa que se pede ao cluster e que diga que ambiente e
(`kube-system/kamba-ambiente`, que a instalacao escreve, KAM-271): outro valor, ou nenhum, recusa
antes de escrever. A segunda e que o Secret dos valores tenha todas as chaves que os moldes leem:
pelos **nomes**, sem ler um valor. Esse Secret escreve-o o comando `segredos`, no proprio no.

Depois, por esta ordem, e o primeiro que falha para tudo:

    1. o espaco, as politicas de rede, os ficheiros, os segredos e o resolvedor;
    2. os que guardam estado (`postgres`, `queue`, `seaweedfs`), ate responderem a sonda;
    3. os passos da base do `db/preparar_staging.py`, os mesmos e pela mesma ordem, cada
       um num `Job` ou dentro do Pod de quem guarda os dados;
    4. a marca `base-preparada`, e o resto da pilha.

Um Pod que abre a base monta essa marca, e o cluster nao o arranca sem ela. Apaga-se antes do
primeiro passo e so volta depois do ultimo: a falha vale tambem para quem aplicar os
manifestos a mao, e para um Pod que reinicie entretanto.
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

from compose_prod import envoy, segredos

from . import fonte, gerar, jobs, lint
from . import valores as valores_mod
from . import versoes as versoes_mod
from .ambiente import STAGING, Ambiente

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
    analisador.add_argument("--contexto", required=True, help="o contexto do ficheiro, pelo nome")
    analisador.add_argument("--configuracao", type=Path, help=f"por omissao, {valores_mod.CONFIGURACAO}")
    analisador.add_argument("--imagens", type=Path, help=f"por omissao, {IMAGENS}")
    analisador.add_argument("--espera", type=int, default=900, help="segundos por cada servico a ficar pronto")
    analisador.add_argument(
        "--sem-objectos-do-cluster", action="store_true",
        help="nao escreve os objectos sem espaco (Namespace, ClusterRole...): ficam com o operador (KAM-328)",
    )


# --------------------------------------------------------------- as recusas


def exigir_ambiente(pedido: str, valores: dict[str, str], ambiente: str) -> None:
    """O pedido e o processo dizem o ambiente deste comando, e nenhum diz outro."""
    if pedido != ambiente:
        raise Recusado(f"o ambiente `{pedido}` nao se aplica aqui: so `{ambiente}`")
    for nome in ("KAMBA_ENV", "KAMBA_AMBIENTE"):
        if valores.get(nome, "") not in ("", ambiente):
            raise Recusado(f"`{nome}` diz `{valores[nome]}`, e aqui so se aplica `{ambiente}`")


def exigir_staging(pedido: str, valores: dict[str, str]) -> None:
    exigir_ambiente(pedido, valores, AMBIENTE)
    if valores.get("KAMBA_DATA_CLASS", "") not in ("", "synthetic"):
        raise Recusado("`KAMBA_DATA_CLASS` nao e `synthetic`: este ambiente nunca tem dados reais")


def exigir_ficheiro_proprio(kubeconfig: Path) -> None:
    """O acesso e um ficheiro dado para isto, e nunca o que esta maquina usa por omissao."""
    if not kubeconfig.is_file():
        raise Recusado("o ficheiro do --kubeconfig nao existe")
    da_maquina = [Path.home() / ".kube" / "config"]
    da_maquina += [Path(p) for p in os.environ.get("KUBECONFIG", "").split(os.pathsep) if p]
    if kubeconfig.resolve() in [p.resolve() for p in da_maquina]:
        raise Recusado("o --kubeconfig e o ficheiro desta maquina: da-se um proprio")


#: Quanto um passo pode demorar. Acaba no cluster, e nao so aqui: um Alembic esquecido e a
#: corrida seguinte eram dois ao mesmo tempo.
TEMPO_DO_PASSO = 3600

#: O que a instalacao (KAM-271) deixa no cluster, e que nenhum argumento diz por ela.
IDENTIDADE = "kamba-ambiente"


def exigir_cluster_de(cluster: Cluster, ambiente: str) -> None:
    """A segunda trava: e o cluster que diz que ambiente e, e le-se antes de escrever."""
    saida = cluster.exigir(
        "get", "configmap", IDENTIDADE, "-n", "kube-system", "--ignore-not-found", "-o", "jsonpath={.data.ambiente}"
    ).strip()
    if saida != ambiente:
        raise Recusado(f"o cluster diz ser `{saida or 'nenhum'}` (kube-system/{IDENTIDADE}): so `{ambiente}`")


def exigir_cluster_de_staging(cluster: Cluster) -> None:
    exigir_cluster_de(cluster, AMBIENTE)


#: So se aplica o que ja fundiu (KAM-350). A 2026-12-14 a migracao 0102 de um ramo por fundir
#: chegou a base de `staging`, e um `aplicar` seguinte, da `main`, nao a desfaz.
PRINCIPAL = "refs/remotes/publico/main"
_COMMIT = re.compile(r"[0-9a-f]{40}")


#: O `release.json` que o *workflow* de release poe na raiz da arvore da imagem (KAM-328).
RELEASE = "release.json"
#: A conta de servico montada no Pod do `puxar` (`tools/release/puxar.py`, `CONTA`). Sem ela nao
#: e o *job* do cluster, e um `release.json` numa copia sem `.git` nao prova nada (revisao do fix).
CONTA_DO_POD = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")


def exigir_da_release(raiz: Path, imagens: dict[str, str]) -> None:
    """Na arvore da imagem de release: as imagens sao as do `release.json` que la vem.

    Essa arvore e um `git archive`, sem `.git` nem `git` na imagem (o defeito do KAM-350: o
    *job* que puxa recusava todas as corridas). A principal prova-se ai pela assinatura: o
    `puxar` so extrai a arvore de uma imagem atestada pelo *workflow* de `refs/heads/main`, e
    o `release.json` e o predicado dessa atestacao. Aqui confere-se que se aplica o que ele diz.
    """
    try:
        release = json.loads((raiz / RELEASE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Recusado(f"{RELEASE}: nao se le, e sem git nao ha outra prova da principal") from None
    if not isinstance(release, dict) or not _COMMIT.fullmatch(str(release.get("commit", ""))):
        raise Recusado(f"{RELEASE} nao diz de que commit e: so se aplica uma release de `main`")
    if imagens.get("commit", release["commit"]) != release["commit"]:
        raise Recusado(f"as imagens sao do commit {imagens['commit']}, e a release do {release['commit']}")
    if {k: v for k, v in imagens.items() if k != "commit"} != release.get("imagens"):
        raise Recusado(f"as imagens nao sao as do {RELEASE}: so se aplica a release atestada")


def exigir_na_principal(raiz: Path, imagens: dict[str, str], principal: str = PRINCIPAL) -> None:
    """O commit das imagens e o `HEAD` (de onde saem os manifestos) estao na principal, e a arvore limpa.

    Sem `.git`, com o `release.json` e dentro do Pod do `puxar`, e a arvore da imagem de release:
    `exigir_da_release`. Fora do Pod a guarda e sempre a do git, que numa copia sem `.git` recusa.
    """
    if not (raiz / ".git").exists() and (raiz / RELEASE).is_file() and CONTA_DO_POD.is_file():
        exigir_da_release(raiz, imagens)
        return

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(["git", "-C", str(raiz), *args], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        except OSError as erro:
            raise Recusado(f"o git nao corre ({erro}): sem ele nao se confere a principal") from None

    # Os por versionar contam: um ficheiro novo tambem entra nos manifestos (o ignorado nao).
    estado = git("status", "--porcelain")
    if estado.returncode != 0:
        raise Recusado(f"o git nao le a arvore: {estado.stderr.strip()}")
    if estado.stdout.strip():
        raise Recusado("a arvore tem alteracoes por committar: os manifestos nao seriam os da principal")
    commit = imagens.get("commit", "")
    if not _COMMIT.fullmatch(commit):
        raise Recusado(f"{Path(IMAGENS).name} nao diz de que commit sao as imagens: corre outra vez o comando das imagens")
    for o_que, sha in (("as imagens", commit), ("o HEAD", "HEAD")):
        if git("merge-base", "--is-ancestor", sha, principal).returncode != 0:
            raise Recusado(
                f"{o_que} ({sha}) nao estao em `{principal}`: so se aplica o que ja fundiu "
                "(se acabou de fundir, `git fetch publico` primeiro)"
            )


def ler_imagens(raiz: Path, caminho: Path | None, servicos: Iterable[fonte.Servico]) -> dict[str, str]:
    ficheiro = caminho or raiz / IMAGENS
    if not ficheiro.is_file():
        raise Recusado(f"falta {ficheiro.name}: e o comando das imagens (KAM-271) que o escreve")
    try:
        dados = json.loads(ficheiro.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise Recusado(f"{ficheiro.name}: nao e JSON") from None
    if not isinstance(dados, dict):
        raise Recusado(f"{ficheiro.name}: nao e um objecto")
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


def _nomes_no_cluster(cluster: Cluster, amb: Ambiente) -> tuple[dict[str, str], set[str]]:
    """O ConfigMap com os nomes das chaves do Secret, e os nomes. **Nunca le o Secret** (ver abaixo)."""
    lido = cluster.exigir("get", "configmap", amb.nomes_do_segredo, "--ignore-not-found", "-o", "json").strip()
    dados = (json.loads(lido).get("data") or {}) if lido else {}
    return dados, set(dados.get("nomes", "").split())


def exigir_valores_no_cluster(cluster: Cluster, classificacao: valores_mod.Classificacao) -> dict[str, str]:
    """As chaves que os moldes leem, todas no Secret; devolve a versao de cada uma (`versoes.do_servico`).

    **Nunca le o Secret**: mesmo com um modelo que so imprime os nomes, a API devolve o objecto
    inteiro ao `kubectl` desta maquina (achado da revisao do KAM-294). Le o ConfigMap que o guiao
    escreve ao lado, com os nomes e a versao.
    """
    dados, nomes_ = _nomes_no_cluster(cluster, classificacao.configuracao.ambiente)
    em_falta = sorted(set(classificacao.base) - nomes_)
    if em_falta:
        raise Recusado(
            f"o Secret `{classificacao.configuracao.ambiente.segredo}` nao tem {len(em_falta)} chave(s): corra antes "
            f"o comando `{'valores-de-prod' if classificacao.configuracao.ambiente.tudo_do_cofre else 'segredos'}` (" + ", ".join(em_falta[:5]) + ("..." if len(em_falta) > 5 else "") + ")"
        )
    return {n: dados[n] for n in ("versao", "versoes") if n in dados}


_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{20,}")


def redigir(texto: str) -> str:
    """Um registo de falha sem nada com forma de segredo: letras e algarismos juntos, 20 ou mais."""
    def trocar(achado: re.Match) -> str:
        palavra = achado.group(0)
        tem = re.search(r"[0-9]", palavra) and re.search(r"[A-Za-z]", palavra)
        return "***" if tem else palavra

    return _TOKEN.sub(trocar, texto)


# -------------------------------------------------------------- os objectos


def _configuracao(nome: str, dados: dict[str, str], amb: Ambiente = STAGING) -> dict:
    return {
        "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": nome, "namespace": amb.espaco}, "data": dados,
    }


def configuracoes(raiz: Path, servicos: dict[str, fonte.Servico], amb: Ambiente = STAGING) -> dict[str, dict]:
    """{nome: ConfigMap} com os ficheiros do repositorio."""

    def texto(caminho: str) -> str:
        return (raiz / caminho).read_text(encoding="utf-8")

    resultado = {
        "lancador": _configuracao("lancador", {"lancador.sh": texto(gerar.LANCADOR)}, amb),
        f"{gerar.DNS}-ficheiros": _configuracao(f"{gerar.DNS}-ficheiros", {"Corefile": gerar.corefile(amb)}, amb),
    }
    for nome, servico in servicos.items():
        dados = {k: texto(c) for _, chaves, _, _ in gerar.ficheiros_de(raiz, servico, amb) for k, c in chaves.items()}
        if dados:
            resultado[f"{nome}-ficheiros"] = _configuracao(f"{nome}-ficheiros", dados, amb)
    return resultado


_NOME_PUBLICO = re.compile(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]*[a-z0-9]")


#: O nome publico, no Service `entrada` do espaco da pilha (`infra/k3s/instalacao/manifestos/rota-publica.yaml`, KAM-581).
LER_O_NOME = ("get", "service", "entrada", "--ignore-not-found", "-o", r"jsonpath={.metadata.annotations.kamba/nome-publico}")
#: Onde estava antes. shortcut: so o tem um servidor por passar ao `kamba-entrada` ou que la voltou;
#: sai com o Secret antigo de `staging`, a partir de 2027-01-07 (KAM-581).
LER_O_NOME_ANTIGO = ("get", "ingress", "entrada", "--ignore-not-found", "-o", "jsonpath={.spec.rules[0].host}")


def escrever_a_entrada(cluster: Cluster, mapas: dict[str, dict]) -> bool:
    """O nome publico, lido do Service `entrada`, no alvo da sonda e na lista do proxy de saida (KAM-522).

    Nunca trava uma instalacao: sem o nome a sonda fica sem alvo, e o alerta `sonda_da_entrada_ausente` di-lo. O nome
    nao se imprime.
    """
    for pedido in (LER_O_NOME, LER_O_NOME_ANTIGO):
        lido = cluster.tentar(*pedido)
        nome = lido.stdout.strip() if lido is not None and lido.returncode == 0 else ""
        if nome:
            break
    if not _NOME_PUBLICO.fullmatch(nome):
        porque = "o cluster nao deixou ler o nome" if lido is None or lido.returncode else "a instalacao nao tem um nome"
        print(f"k3s_staging: aviso: a entrada publica fica sem sonda ({porque})", file=sys.stderr)
        return False
    for mapa, fim, texto in (
        ("prometheus-ficheiros", "-entrada.yml", lambda _: json.dumps([{"targets": [nome]}]) + "\n"),
        (f"{gerar.PROXY}-ficheiros", "-envoy.yaml", lambda antes: antes.replace(envoy.ENTRADA_POR_ESCREVER, nome)),
    ):
        dados = mapas[mapa]["data"]
        chave = next(c for c in dados if c.endswith(fim))
        dados[chave] = texto(dados[chave])
    return True


def resumo(*partes: object) -> str:
    """Muda quando um ficheiro ou um segredo muda, e o Pod troca-se."""
    return hashlib.sha256(json.dumps(partes, sort_keys=True).encode()).hexdigest()[:16]


def nomes(resolvedor: str, amb: Ambiente = STAGING) -> dict:
    return {
        "nameservers": [resolvedor],
        "options": [{"name": "ndots", "value": "1"}],
        "searches": [f"{amb.espaco}.svc.cluster.local"],
    }


def completar(
    objecto: dict, imagens: dict[str, str], resolvedor: str, marcas: dict[str, str], imagem_de_espera: str,
    amb: Ambiente = STAGING,
) -> dict:
    """O manifesto versionado, com o que nao se versiona."""
    if objecto["kind"] not in ("Deployment", "CronJob") or objecto["metadata"]["name"] == gerar.DNS:
        return objecto
    objecto = json.loads(json.dumps(objecto))
    if objecto["kind"] == "CronJob":
        # KAM-280: o Pod de cada execucao, com a imagem, o resumo e o resolvedor dos servicos.
        modelo = objecto["spec"]["jobTemplate"]["spec"]["template"]
    else:
        modelo = objecto["spec"]["template"]
    origem = objecto["metadata"].get("annotations", {}).get(gerar.ORIGEM)
    if origem:
        modelo["spec"]["containers"][0]["image"] = imagens[origem]
    for entrada in modelo["spec"].get("initContainers", []):
        # KAM-309 e KAM-459: a espera e o `pg_isready` da imagem do `postgres`, que nao muda com a release.
        entrada["image"] = imagem_de_espera
    modelo["metadata"]["annotations"] = {"kamba/resumo": marcas[objecto["metadata"]["name"]]}
    if modelo["spec"]["dnsPolicy"] == "None":
        modelo["spec"]["dnsConfig"] = nomes(resolvedor, amb)
    return objecto


# ---------------------------------------------------------------- o cluster


#: Os objectos do cluster, e nao do espaco, que os manifestos trazem.
DO_CLUSTER = ("Namespace", "ClusterRole", "ClusterRoleBinding")


def do_cluster(objecto: dict) -> bool:
    """Um objecto sem espaco: um dos `DO_CLUSTER`, ou qualquer outro sem `metadata.namespace`."""
    return objecto["kind"] in DO_CLUSTER or (
        objecto["kind"] != "List" and not objecto.get("metadata", {}).get("namespace")
    )


SONDAS = ("readinessProbe", "livenessProbe", "startupProbe")


def _tipo(sonda: dict) -> str | None:
    return next((k for k in ("exec", "httpGet", "tcpSocket", "grpc") if k in sonda), None)


class Cluster:
    """O `kubectl`, sempre com o ficheiro que lhe deram e o espaco desta pilha."""

    #: Com `--sem-objectos-do-cluster` (o *job* que puxa, KAM-328): os objectos sem espaco nao
    #: se escrevem. A conta do *job* so tem `Role`, e quem cria uma `ClusterRole` tem de ter
    #: as permissoes que ela da; ficam com o operador, pelo caminho manual do runbook §3.1.
    so_do_espaco: bool = False
    #: As nossas imagens desta release, por *digest*; o `correr` escreve-as depois de as ler (KAM-422).
    imagens_da_release: tuple[str, ...] = ()
    #: De que ambiente e o cluster: o espaco em que se fala e quem fica dono dos campos.
    amb: Ambiente = STAGING

    @property
    def gestor(self) -> str:
        return self.amb.espaco

    def __init__(self, kubeconfig: Path, contexto: str, espera: int) -> None:
        self.kubeconfig = kubeconfig.resolve()
        self.contexto = contexto
        self.espera = espera

    def correr(self, *args: str, entrada: str | None = None, tempo: float = 1800) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["kubectl", "--kubeconfig", str(self.kubeconfig), "--context", self.contexto, "-n", self.amb.espaco, *args],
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

    def tentar(self, *args: str) -> subprocess.CompletedProcess[str] | None:
        """Para o que se faz mesmo depois de uma falha: nunca levanta."""
        try:
            return self.correr(*args)
        except (subprocess.TimeoutExpired, OSError):
            return None

    def aplicar(self, objectos: list[dict]) -> None:
        if self.so_do_espaco:
            saltados = [o for o in objectos if do_cluster(o)]
            if saltados:
                print("saltado, fica com o operador: " + " ".join(
                    f"{o['kind']}/{o['metadata']['name']}" for o in saltados
                ))
            objectos = [o for o in objectos if not do_cluster(o)]
            if not objectos:
                # Uma `List` vazia o `kubectl apply` recusa-a.
                return
        self.alinhar_sondas(objectos)
        # KAM-424: o `prontos` da a cada Deployment a espera vezes as replicas que lhe pedimos.
        self.replicas_pedidas = {**getattr(self, "replicas_pedidas", {}), **{
            o["metadata"]["name"]: max(1, int(o.get("spec", {}).get("replicas") or 1))
            for o in objectos if o["kind"] == "Deployment"
        }}
        # Do lado do servidor: a outra forma guarda uma copia do Secret numa anotacao. E a
        # lista vai pela entrada: nenhum valor passa por um argumento nem por um ficheiro.
        self.exigir(
            "apply", "--server-side", "--field-manager", self.gestor, "--force-conflicts", "-f", "-",
            entrada=json.dumps({"apiVersion": "v1", "kind": "List", "items": objectos}),
        )
        print("aplicado: " + " ".join(f"{o['kind']}/{o['metadata']['name']}" for o in objectos))

    def alinhar_sondas(self, objectos: list[dict]) -> None:
        """Uma sonda que muda de tipo troca-se antes do `apply` (KAM-423).

        O `rollout undo` de uma reversao deixa o gestor `kubectl` dono da sonda antiga, e o
        `apply` do lado do servidor nao tira campos de outro dono: juntava o `exec` antigo ao
        `httpGet` novo, e a API recusa a sonda com dois tipos. Um `replace` por JSON patch
        nao depende de quem e dono do campo.

        KAM-469: uma sonda que a release deixa de trazer tira-se da mesma maneira, e pela mesma razao. Sem isto,
        retirar a `startupProbe` depois de um `rollout undo` deixava-a no cluster, a reiniciar um dia o contentor.
        """
        novos = {o["metadata"]["name"]: o for o in objectos if o["kind"] == "Deployment"}
        if not novos:
            return
        saida = self.exigir("get", "deployment", *novos, "--ignore-not-found", "-o", "json").strip()
        lido = json.loads(saida) if saida else {"items": []}
        for vivo in lido["items"] if lido.get("kind") == "List" or "items" in lido else [lido]:
            nome = vivo["metadata"]["name"]
            pedidos = {c["name"]: c for c in novos[nome]["spec"]["template"]["spec"]["containers"]}
            trocas = [
                {"op": "replace", "path": f"/spec/template/spec/containers/{i}/{s}", "value": pedidos[c["name"]][s]}
                for i, c in enumerate(vivo["spec"]["template"]["spec"]["containers"])
                for s in SONDAS
                if s in c and s in pedidos.get(c["name"], {}) and _tipo(c[s]) != _tipo(pedidos[c["name"]][s])
            ] + [
                {"op": "remove", "path": f"/spec/template/spec/containers/{i}/{s}"}
                for i, c in enumerate(vivo["spec"]["template"]["spec"]["containers"])
                for s in SONDAS
                if s in c and c["name"] in pedidos and s not in pedidos[c["name"]]
            ]
            if trocas:
                self.exigir("patch", "deployment", nome, "--type", "json", "--field-manager", self.gestor,
                            "-p", json.dumps(trocas))
                print(f"sondas trocadas ou retiradas: deployment/{nome} ({len(trocas)})")

    def prontos(self, implantacoes: Iterable[str]) -> None:
        """Cada Deployment pronto no prazo; o primeiro que falha diz o nome (KAM-422).

        Sem o nome, o registo do `puxar` dizia so «kubectl rollout saiu com 1» e nao se sabia
        qual reverter nem porque. A ultima linha do `kubectl`, redigida, vai na mensagem.
        """
        for nome in implantacoes:
            # KAM-424: a espera e por replica. O *rolling update* troca um Pod de cada vez, e com o no
            # carregado o `gwy` de duas replicas levou 166 s contra os 120 s de uma espera so.
            espera = self.espera * max(getattr(self, "replicas_pedidas", {}).get(nome, 1), gerar.ESPERAS.get(nome, 1))
            try:
                self.exigir("rollout", "status", f"deployment/{nome}", f"--timeout={espera}s", tempo=espera + 60)
            except Falhou as erro:
                linhas = redigir(erro.saida).strip().splitlines()
                raise Falhou(f"deployment/{nome} nao ficou pronto em {espera} s: {erro}"
                             + (f" ({linhas[-1][:200]})" if linhas else ""), erro.saida) from None


# ------------------------------------------------------- os passos da base


#: O que o contentor de entrada de cada passo corre (KAM-294); vive no `gerar` desde o KAM-309,
#: que o pos tambem nos `CronJob`.
ESPERA_PELA_BASE = gerar.ESPERA_PELA_BASE


def trabalho(nome: str, imagem: str, comando: list[str], resolvedor: str, dono: tuple[int, int],
             memoria: list[tuple[str, str]], redes: tuple[str, ...], recursos: dict, chaves: list[str] | None = None,
             imagem_de_espera: str = "", amb: Ambiente = STAGING) -> dict:
    """Um passo unico, com o mesmo endurecimento dos servicos, e o seu molde.

    Sem `chaves`, a forma de antes do KAM-294: o trabalho monta um Secret proprio (`_segredo`),
    que quem o chama escreve, e nao espera pela base. E a do `db/loja_staging.py` (KAM-276).
    """
    pares = [gerar.memoria(f"memoria-{i}", c, t) for i, (c, t) in enumerate(memoria)]
    if chaves is None:
        pares.append(gerar.montagem_do_segredo_proprio(nome))
        return _job(nome, imagem, comando, resolvedor, dono, redes, recursos, pares, [], amb)
    pares.append(gerar.montagem_dos_segredos(f"{nome}-segredos", chaves, amb))
    entrada = [gerar.contentor_de_espera(imagem_de_espera)]
    return _job(nome, imagem, comando, resolvedor, dono, redes, recursos, pares, entrada, amb)


def _job(nome: str, imagem: str, comando: list[str], resolvedor: str, dono: tuple[int, int],
         redes: tuple[str, ...], recursos: dict, pares: list[tuple[dict, dict]], entrada: list[dict],
         amb: Ambiente = STAGING) -> dict:
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": nome, "namespace": amb.espaco, "labels": {gerar.NOME: nome}},
        "spec": {
            # Um passo que falha para a preparacao: quem repete e quem a corre.
            "backoffLimit": 0,
            "activeDeadlineSeconds": TEMPO_DO_PASSO,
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
                    "dnsConfig": nomes(resolvedor, amb), "dnsPolicy": "None", "enableServiceLinks": False,
                    **({"initContainers": entrada} if entrada else {}),
                    "restartPolicy": "Never", "securityContext": gerar.do_pod(dono[1]),
                    "volumes": [v for v, _ in pares],
                },
            },
        },
    }


def _segredo(nome: str, texto: str) -> dict:
    """O Secret proprio de um trabalho sem `chaves` (a forma de antes do KAM-294)."""
    return {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": nome, "namespace": gerar.ESPACO},
        "data": {"segredos.env": base64.b64encode(texto.encode()).decode()},
    }


def ler_valores(raiz: Path, ficheiro: Path | None) -> dict[str, str]:
    """Os valores de um ficheiro de ambiente, ou do processo: so para o `db/loja_staging.py`.

    O `aplicar` deixou de os ler (KAM-294): os da pilha geram-se no no e nao saem de la.
    """
    if ficheiro is None:
        return dict(os.environ)
    passo = preparar_staging(raiz)
    try:
        return passo.ler_ambiente(ficheiro.read_text(encoding="utf-8"), os.environ)
    except (passo.AmbienteRecusado, passo.gerar.ConfiguracaoInvalida, OSError) as erro:
        raise Recusado(f"o ficheiro de ambiente nao serve: {erro}") from None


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

    def __init__(self, cluster: Cluster, passo, classificacao: valores_mod.Classificacao | None, imagens: dict[str, str],
                 servicos: dict[str, fonte.Servico], resolvedor: str, intervalo: float = 2) -> None:
        self.cluster = cluster
        self.passo = passo
        self.classificacao = classificacao
        #: So o que nao e segredo (os nomes da base e do *bucket*): os passos leem-nos daqui.
        #: Sem classificacao (o `db/loja_staging.py`), so o `exigir` e o `_esperar` servem.
        self.valores = dict(classificacao.configuracao.valores) if classificacao is not None else {}
        self.imagens = imagens
        self.servicos = servicos
        self.resolvedor = resolvedor
        self.intervalo = intervalo
        self.feitos = 0
        self.amb = classificacao.configuracao.ambiente if classificacao is not None else STAGING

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

    def tem(self, nome: str) -> bool:
        """Ha chave com este nome no Secret? O valor pode vir vazio, e quem o le trata-o como se nao houvesse."""
        return nome in self.valores or nome in _nomes_no_cluster(self.cluster, self.amb)[1]

    def na_base(self, pedidas: tuple[str, ...], *comando: str) -> str:
        """Os passos da base: o que pedem, lido do Secret ou da configuracao, e mais nada."""
        base = self.classificacao.base
        # O `DO_BOOTSTRAP` repete o `POSTGRES_PASSWORD` (e do admin e de um papel), e a API recusa
        # dois itens com o mesmo caminho (medido no no).
        pedidas = tuple(dict.fromkeys(pedidas))
        # So se pedem quando o Secret as tem (`tem`), mesmo que nenhum molde as leia.
        opcionais = set(self.passo.DO_BOOTSTRAP_SE_HOUVER)
        sem_origem = [n for n in pedidas if n not in self.valores and n not in base and n not in opcionais]
        if sem_origem:
            raise self.passo.Falha("o passo pede o que nenhum molde le: " + ", ".join(sem_origem))
        lidas = sorted(n for n in pedidas if n not in self.valores)
        linhas = [f"IFS= read -r {n} < {valores_mod.PASTA}/{n} || :" for n in lidas]
        linhas += [f'{n}="{valores_mod._aspas(self.valores[n])}"' for n in pedidas if n in self.valores]
        linhas += [f'{n}="${{{n}{"" if n in opcionais else ":?"}}}"' for n in lidas] + ['KAMBA_DB_HOST="postgres"', 'KAMBA_DB_PORT="5432"']
        uid = segredos.UID_POR_NOME["nobody"]
        return self._trabalho(
            self.imagens[DB], list(comando), (uid, uid), [("/tmp", "64Mi")], ("data",), gerar.recursos(1024, "1.0"),
            "\n".join(linhas) + "\n", lidas,
        )

    def _no_servico(self, s: fonte.Servico, comando: list[str]) -> str:
        texto, chaves = valores_mod.molde(s, self.classificacao)
        return self._trabalho(
            s.imagem or self.imagens[s.dockerfile or ""], [*s.entrada[len(fonte.LANCADOR):], *comando], (s.uid, s.gid),
            [(c, t or "64Mi") for c, t in s.tmpfs], s.redes, gerar.recursos(s.memoria_mib, s.cpus), texto, chaves,
            s.literais,
        )

    def _trabalho(self, imagem: str, comando: list[str], dono: tuple[int, int], memoria: list[tuple[str, str]],
                  redes: tuple[str, ...], recursos: dict, molde: str, chaves: list[str],
                  literais: dict[str, str] | None = None) -> str:
        self.feitos += 1
        nome = f"passo-{self.feitos}"
        objecto = trabalho(
            nome, imagem, comando, self.resolvedor, dono, memoria, redes, recursos, chaves,
            self.servicos["postgres"].imagem or "", self.amb,
        )
        if literais:
            objecto["spec"]["template"]["spec"]["containers"][0]["env"] = [
                {"name": k, "value": v} for k, v in sorted(literais.items())
            ]
        # Um Job nao se altera: o da corrida anterior sai, e o mesmo passo corre outra vez.
        self._cluster("delete", "job", nome, "--ignore-not-found", "--cascade=foreground", "--wait=true")
        try:
            self.cluster.aplicar([gerar.configmap_do_molde(nome, molde, self.amb), objecto])
            return self._esperar(nome)
        except Falhou as erro:
            raise self.passo.Falha(f"{erro}\n{redigir(erro.saida)[-1500:]}") from None
        finally:
            self.cluster.tentar("delete", "configmap", f"{nome}-segredos", "--ignore-not-found")

    def _esperar(self, nome: str, tempo: float = TEMPO_DO_PASSO + 60) -> str:
        fim = time.monotonic() + tempo
        while time.monotonic() < fim:
            estado = json.loads(self.cluster.exigir("get", "job", nome, "-o", "json")).get("status", {})
            if estado.get("succeeded"):
                return self.cluster.exigir("logs", f"job/{nome}", "-c", nome)
            if estado.get("failed"):
                registo = self.cluster.tentar("logs", f"job/{nome}", "-c", nome)
                raise Falhou("o trabalho falhou", registo.stdout + registo.stderr if registo else "")
            time.sleep(self.intervalo)
        raise Falhou("o trabalho passou do tempo")

    def _cluster(self, *args: str) -> str:
        try:
            return self.cluster.exigir(*args)
        except Falhou as erro:
            raise self.passo.Falha(f"{erro}\n{redigir(erro.saida)[-1500:]}") from None


# ------------------------------------------------------------------- correr


def api_do_cluster(cluster: Cluster) -> dict:
    """A saida do resolvedor, para os enderecos que a API tem agora.

    Pelo nome, e nao pela etiqueta `kubernetes.io/service-name`: o *job* que puxa (KAM-328) so
    tem `get` a esta `EndpointSlice` por `resourceNames`, e um `list` por etiqueta nao passa
    por ai. O nome `kubernetes` foi CONFIRMADO no no a 2026-12-10 (k3s v1.37.2).
    """
    fatia = json.loads(cluster.exigir("get", "endpointslice", "kubernetes", "-n", "default", "-o", "json"))
    enderecos = sorted({a for e in fatia.get("endpoints") or [] for a in e["addresses"] if ":" not in a})
    portas = {p["port"] for p in fatia.get("ports") or []}
    if not enderecos or len(portas) != 1:
        raise Falhou("a API do cluster nao diz onde esta")
    return gerar.api_do_cluster(enderecos, portas.pop(), cluster.amb)


def correr(raiz: Path, opcoes: argparse.Namespace, cluster_de: Callable[..., Cluster] = Cluster) -> int:
    exigir_staging(opcoes.ambiente, dict(os.environ))
    exigir_ficheiro_proprio(opcoes.kubeconfig)
    configuracao = valores_mod.Configuracao(raiz, opcoes.configuracao)
    exigir_staging(opcoes.ambiente, configuracao.valores)
    if configuracao.valores != valores_mod.Configuracao(raiz).valores and not getattr(opcoes, "ensaio", False):
        # Os moldes dos servicos levam os literais da versionada: outra so os passos a veriam.
        raise Recusado("a --configuracao tem outros valores do que a versionada: os moldes nao os veriam")

    def provar(imagens: dict[str, str]) -> None:
        if not getattr(opcoes, "ensaio", False):
            # O ensaio do KAM-272 corre de proposito sobre um ramo por fundir, num k3s descartavel.
            exigir_na_principal(raiz, imagens)

    feito = por_no_cluster(raiz, opcoes, cluster_de, configuracao, provar)
    if feito == 0:
        g2(raiz, opcoes)
    return feito


def por_no_cluster(raiz: Path, opcoes: argparse.Namespace, cluster_de: Callable[..., Cluster],
                   configuracao: valores_mod.Configuracao, provar: Callable[[dict[str, str]], None],
                   travar: Callable[[Cluster], None] = lambda cluster: None, com_base: bool = True) -> int:
    """O que e igual nos dois ambientes, depois das recusas de cada um: le, confere o cluster, e aplica.

    `provar` recusa imagens de que nao se sabe a origem; `travar` corre com o cluster a mao e antes da primeira escrita.
    `com_base=False` repoe uma versao anterior: a base nao anda para tras, e os passos dela nao correm (KAM-574).
    """
    amb = configuracao.ambiente
    servicos = fonte.ler(raiz, amb)
    classificacao = valores_mod.Classificacao(raiz, servicos, configuracao)
    imagens = ler_imagens(raiz, opcoes.imagens, servicos.values())
    provar(imagens)
    mapas = configuracoes(raiz, servicos, amb)
    divergentes = gerar.gerar(raiz, escrever=False, amb=amb)
    if divergentes:
        raise Recusado("os manifestos versionados nao sao os gerados: " + ", ".join(divergentes))
    objectos = lint.ler(raiz, amb)
    cluster = cluster_de(opcoes.kubeconfig, opcoes.contexto, opcoes.espera)
    cluster.amb = amb
    cluster.so_do_espaco = getattr(opcoes, "sem_objectos_do_cluster", False)
    # So as que os servicos e os passos da base usam: o ficheiro pode trazer outras (achado da revisao do KAM-422).
    cluster.imagens_da_release = tuple(sorted({imagens[s.dockerfile] for s in servicos.values() if s.dockerfile} | {imagens[DB]}))
    try:
        exigir_cluster_de(cluster, amb.nome)
        travar(cluster)
        versao = exigir_valores_no_cluster(cluster, classificacao)
        escrever_a_entrada(cluster, mapas)
        return _aplicar(raiz, cluster, objectos, servicos, imagens, mapas, classificacao, versao, com_base)
    except Falhou as erro:
        # A ultima linha da saida, redigida, diz porque (KAM-423): o `puxar` so dizia «apply saiu com 1».
        linhas = redigir(erro.saida).strip().splitlines()
        cauda = f" ({linhas[-1][:300]})" if linhas and linhas[-1][:200] not in str(erro) else ""
        print(f"k3s_staging: {erro}{cauda}", file=sys.stderr)
        return 1


#: O que o G2 diz no fim. So o primeiro deixa testar.
PODES_TESTAR = ("k3s_staging: G2 verde, a jornada do cliente passou em staging: podes testar"
                " (com o destino sintetico, o aceite da Graph e a reactivacao do PARAR ficam por medir)")
NAO_TESTES = "k3s_staging: G2 (aviso) vermelho: a jornada do cliente falhou em staging; nao testes ainda"


def g2(raiz: Path, opcoes: argparse.Namespace, correr_jornada: Callable[..., int] | None = None) -> int:
    """O gate G2 (KAM-351): a jornada do cliente depois do `aplicar`, **em aviso**.

    O aviso «podes testar» so sai com a jornada verde; vermelha, diz-se e o `aplicar` sai na mesma com 0.
    Passar o G2 a bloquear e decisao do fundador, depois de uma semana a medir falsos alarmes.

    Corre sempre, com o `kubectl` do proprio `aplicar` (o `--kubeconfig` e o `--contexto`): e assim que
    chega ao `release staging` do `puxar`, que corre no cluster sem `ssh` (KAM-351; ate aqui pedia o `ssh`
    do no, e a instalacao automatica nunca o corria).
    """
    from . import jornada

    destino = argparse.Namespace(ambiente=opcoes.ambiente, kubeconfig=opcoes.kubeconfig, contexto=opcoes.contexto)
    try:
        codigo = (correr_jornada or jornada.comando)(raiz, destino)
    except Exception as erro:  # noqa: BLE001 - em aviso: nada do G2 muda o codigo do `aplicar`.
        print("k3s_staging: G2 nao correu: " + type(erro).__name__, file=sys.stderr)
        codigo = 1
    print(PODES_TESTAR if codigo == 0 else NAO_TESTES)
    return codigo


def publicos(cluster: Cluster, configuracao: valores_mod.Configuracao) -> dict[str, str]:
    """O que os passos da base leem e que em `prod` vem do cofre sem ser segredo: do ConfigMap dos nomes."""
    if not configuracao.publicos:
        return {}
    lido = cluster.exigir("get", "configmap", cluster.amb.nomes_do_segredo, "--ignore-not-found", "-o", "json").strip()
    dados = json.loads(lido).get("data", {}) if lido else {}
    return {n: dados[n] for n in sorted(configuracao.publicos) if dados.get(n)}


def _preparar_a_base(raiz: Path, cluster: Cluster, servicos: dict[str, fonte.Servico], imagens: dict[str, str],
                     classificacao: valores_mod.Classificacao, resolvedor: str) -> bool:
    passo = preparar_staging(raiz)
    passos = passo.PASSOS if cluster.amb is STAGING else passo.PASSOS_DE_PROD
    pilha = PilhaDoCluster(cluster, passo, classificacao, imagens, servicos, resolvedor)
    pilha.valores |= publicos(cluster, classificacao.configuracao)
    # Antes do primeiro passo, e nao depois de um que falhe: assim, o que quer que corra mal
    # daqui para a frente deixa a base por preparar, e nenhum Pod novo a abre.
    cluster.exigir("delete", "configmap", gerar.MARCA, "--ignore-not-found")
    if passo.preparar(pilha, passos) != 0:
        return False
    cluster.aplicar([_configuracao(gerar.MARCA, {"passos": " ".join(passos)}, cluster.amb)])
    return True


def _aplicar(raiz: Path, cluster: Cluster, objectos: lint.Objectos, servicos: dict[str, fonte.Servico],
             imagens: dict[str, str], mapas: dict[str, dict], classificacao: valores_mod.Classificacao,
             versao: dict[str, str] | None = None, com_base: bool = True) -> int:
    amb = cluster.amb
    for ficheiro in ("00-espaco.yaml", "10-rede.yaml"):
        cluster.aplicar(objectos[ficheiro])
    cluster.aplicar(list(mapas.values()))
    cluster.aplicar([*objectos["20-dns.yaml"], api_do_cluster(cluster)])
    cluster.prontos([gerar.DNS])
    resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
    moldes = {o["metadata"]["name"]: o["data"] for f in objectos.values() for o in f if o["kind"] == "ConfigMap"}
    de_agendados = {o["metadata"]["name"]: o for o in objectos.get(jobs.MANIFESTO.rsplit("/", 1)[1], [])
                    if o["kind"] == "CronJob"}

    def dos_valores(objectos_: Iterable[dict]) -> str:
        return versoes_mod.do_servico(versao or {}, objectos_, (amb.segredo, amb.segredo_das_trocas))

    marcas = {
        # KAM-610: a versao das chaves que o servico le entra no resumo: um valor que muda troca os Pods que o leem.
        n: resumo(
            moldes.get(f"{n}-segredos"), mapas["lancador"]["data"], mapas.get(f"{n}-ficheiros", {}).get("data"),
            dos_valores(o for o in objectos[f"{n}.yaml"] if o["kind"] == "Deployment"),
        )
        for n in servicos
    } | {
        # Os *jobs* (KAM-280): o molde deles e a versao das chaves que leem, como os servicos.
        j.nome: resumo(moldes.get(f"{j.nome}-segredos"), mapas["lancador"]["data"], dos_valores([de_agendados[j.nome]]))
        for j in jobs.agendados(jobs.ler(raiz, amb))
    }

    espera = servicos["postgres"].imagem or ""

    def dos(quais: Iterable[str]) -> list[dict]:
        return [completar(o, imagens, resolvedor, marcas, espera, amb) for n in quais for o in objectos[f"{n}.yaml"]]

    cluster.aplicar(dos(gerar.ESTADO))
    cluster.prontos(gerar.ESTADO)
    if com_base and not _preparar_a_base(raiz, cluster, servicos, imagens, classificacao, resolvedor):
        return 1
    resto = [n for n in servicos if n not in gerar.ESTADO]
    cluster.aplicar(dos(resto))
    cluster.prontos(resto)
    print(f"k3s_staging: {len(servicos)} servicos prontos")
    # KAM-280: os *jobs* por ultimo, quando o que eles abrem ja responde: os moldes e os `CronJob`.
    agenda = [completar(o, imagens, resolvedor, marcas, espera, amb) for o in objectos.get(jobs.MANIFESTO.rsplit("/", 1)[1], [])]
    if agenda:
        cluster.aplicar(agenda)
        print(f"k3s_staging: {sum(o['kind'] == 'CronJob' for o in agenda)} jobs agendados")
    return 0
