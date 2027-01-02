"""O que o guiao da compra real pede ao cluster: as travas, a conferencia, a saude e a base.

Nada aqui escreve no cluster a nao ser o `Job` das leituras (`base.py`), que se chama
`compra-N` (nunca o `passo-N` do `aplicar` nem o `loja-N` da loja, que um `Job` com o mesmo
nome apagava a meio) e sai do cluster no fim, com o molde dele. **Nunca se pede um
Secret:** a API devolve-o inteiro, valores incluidos, a quem o pede (achado da revisao do
KAM-294). Os Deployments, os Pods e os ConfigMaps nao levam valores de segredo: os moldes
leem-nos do Secret, dentro do Pod.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from k3s_staging import aplicar, fonte, gerar, lint
from k3s_staging import valores as valores_mod

from . import base

#: O que o Job das leituras le do Secret do no: o nome da base e as senhas dos dois papeis
#: de `base.PAPEIS`. O dono da base nao: o `db/ligacao.py` reserva-o ao `bootstrap.py`.
DA_BASE = ("KAMBA_DB_NAME", "KAMBA_SECRET_DB_BATCH_PASSWORD", "KAMBA_SECRET_DB_APP_PASSWORD")

#: As cargas que podem correr uma peca. Cada uma compara-se com o manifesto versionado do
#: mesmo nome; uma que nao esteja la e um achado.
CARGAS = ("deployments", "statefulsets", "daemonsets", "cronjobs")
_TIPO = {"deployments": "Deployment", "statefulsets": "StatefulSet", "daemonsets": "DaemonSet",
         "cronjobs": "CronJob"}

#: Os nomes que dao a peca do §6 do ADR-L013 a um achado. **Nao sao a conferencia**: a
#: conferencia e a comparacao inteira com o versionado (`conferir`), e estes so nomeiam.
#:
#: * o simulador da Meta (`tools/meta-sim`) e o Graph falso do *compose* de `dev` (peca 34);
#: * a variavel que troca a base da Graph (`KAMBA_META_GRAPH_BASE`, peca 27), procurada
#:   tambem nas chaves e nos valores de todos os ConfigMaps;
#: * a base do facilitador e o adaptador (pecas 17 e 16).
SIMULADORES = ("meta-sim", "graph-falso")
VARIAVEL_DA_GRAPH = "KAMBA_META_GRAPH_BASE"
VARIAVEL_DO_FACILITADOR = "KAMBA_PAY_PROXYPAY_BASE"
VARIAVEL_DO_ADAPTADOR = "KAMBA_PAY_PROXYPAY_ENABLED"
PECA_DA_VARIAVEL = {VARIAVEL_DA_GRAPH: "27", VARIAVEL_DO_FACILITADOR: "17", VARIAVEL_DO_ADAPTADOR: "16"}

#: Quanto tempo de pe a pilha tem de mostrar sem reiniciar (critério do bloco).
MINUTOS_DE_SAUDE = 10

#: Os donos de um Pod que a pilha tem: as replicas de um Deployment e os passos (`Job`).
DONOS_DE_POD = ("ReplicaSet", "Job")


class Recusado(ValueError):
    """Uma trava, ou o que falta para comecar. Saida 2, e nada se pediu ao cluster."""


@dataclasses.dataclass(frozen=True)
class Achado:
    """Uma peca que nao e a do produto. `peca` e o numero do §6 do ADR-L013, ou `-`."""

    peca: str
    onde: str
    razao: str

    def como_dict(self) -> dict:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------- as travas


def abrir(raiz: Path, ambiente: str, kubeconfig: Path, contexto: str, espera: int,
          cluster_de: Callable[..., aplicar.Cluster] = aplicar.Cluster,
          processo: Mapping[str, str] = os.environ):
    """As duas travas do `aplicar`, pela mesma ordem, e so depois o cluster.

    1. o ambiente: `staging` no argumento, sem que o processo nem a configuracao versionada
       digam outro, e os dados declarados sinteticos;
    2. o cluster: o `--kubeconfig` e um ficheiro proprio, e o `kube-system/kamba-ambiente`
       diz `staging` (KAM-271).
    """
    try:
        aplicar.exigir_staging(ambiente, dict(processo))
        configuracao = valores_mod.Configuracao(raiz)
        aplicar.exigir_staging(ambiente, configuracao.valores)
        aplicar.exigir_ficheiro_proprio(kubeconfig)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    cluster = cluster_de(kubeconfig, contexto, espera)
    try:
        aplicar.exigir_cluster_de_staging(cluster)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    return cluster, configuracao


# ---------------------------------------------------------- a conferencia


@dataclasses.dataclass(frozen=True)
class Versionado:
    """O que o `aplicar` poe no cluster a partir desta arvore, na forma que se compara."""

    cargas: dict[tuple[str, str], list]
    configmaps: dict[str, dict]


def _modelo(objecto: dict) -> dict:
    spec = objecto.get("spec", {})
    if objecto.get("kind") == "CronJob":
        spec = spec.get("jobTemplate", {}).get("spec", {})
    return spec.get("template", {}).get("spec", {})


def _fonte(volume: dict) -> list:
    """De onde vem um volume, sem os campos que a API acrescenta por omissao."""
    if "projected" in volume:
        return sorted(
            (tipo, (fonte_.get(tipo) or {}).get("name", ""))
            for fonte_ in volume["projected"].get("sources", []) for tipo in fonte_
        )
    for tipo in ("configMap", "secret", "persistentVolumeClaim", "emptyDir", "hostPath"):
        if tipo in volume:
            corpo = volume[tipo] or {}
            return [(tipo, corpo.get("name") or corpo.get("secretName") or corpo.get("claimName")
                     or corpo.get("path") or corpo.get("medium") or "")]
    return [("outro", sorted(volume))]


def _origem(valor_de: Mapping | None):
    if not valor_de:
        return None
    return sorted((tipo, (corpo or {}).get("name"), (corpo or {}).get("key"), (corpo or {}).get("fieldPath"))
                  for tipo, corpo in valor_de.items())


def forma(objecto: dict) -> list:
    """A forma de uma carga que decide que peca corre: contentores, comandos, variaveis e volumes.

    Fica de fora so o que a API acrescenta por omissao ou o `aplicar` muda de corrida para
    corrida (recursos, sondas, anotacoes, o `dnsConfig` com o endereco do resolvedor).
    """
    spec = _modelo(objecto)
    contentores = []
    for grupo in ("initContainers", "containers"):
        for c in spec.get(grupo, []) or []:
            contentores.append({
                "grupo": grupo, "nome": c.get("name"), "imagem": c.get("image", ""),
                "command": c.get("command") or [], "args": c.get("args") or [],
                "env": [(v.get("name"), v.get("value"), _origem(v.get("valueFrom"))) for v in c.get("env") or []],
                "envFrom": sorted((tipo, (corpo or {}).get("name")) for e in c.get("envFrom") or []
                                  for tipo, corpo in e.items() if tipo != "prefix"),
                "montagens": sorted((m.get("name"), m.get("mountPath"), m.get("subPath")) for m in c.get("volumeMounts") or []),
            })
    volumes = sorted((v.get("name"), _fonte(v)) for v in spec.get("volumes") or [])
    return json.loads(json.dumps([contentores, volumes, spec.get("hostNetwork", False)]))


def versionado(raiz: Path, imagens: Mapping[str, str], cluster=None) -> Versionado:
    """As cargas e os ConfigMaps da arvore, com a imagem e o nome publico (KAM-522) que o `aplicar` lhes da."""
    cargas: dict[tuple[str, str], list] = {}
    configmaps: dict[str, dict] = {}
    servicos = fonte.ler(raiz)
    for objectos in lint.ler(raiz).values():
        for o in objectos:
            nome = o["metadata"]["name"]
            if o.get("kind") == "ConfigMap":
                configmaps[nome] = dict(o.get("data") or {})
            if o.get("kind") not in _TIPO.values():
                continue
            o = json.loads(json.dumps(o))
            origem = o["metadata"].get("annotations", {}).get(gerar.ORIGEM)
            if origem:
                _modelo(o)["containers"][0]["image"] = imagens[origem]
            for entrada in _modelo(o).get("initContainers", []):
                # KAM-459: a espera corre na imagem do `postgres`, como no `aplicar.completar`.
                entrada["image"] = servicos["postgres"].imagem
            cargas[(o["kind"], nome)] = forma(o)
    mapas = aplicar.configuracoes(raiz, servicos)
    if cluster is not None:
        aplicar.escrever_a_entrada(cluster, mapas)
    for mapa in mapas.values():
        configmaps[mapa["metadata"]["name"]] = dict(mapa.get("data") or {})
    return Versionado(cargas, configmaps)


def _nomear(nome: str, esperada: list, vista: list) -> Achado:
    """Que peca e, quando a diferenca a diz; senao, `-`, com o que difere."""
    def variaveis(f):
        return {(c["nome"], v[0]): v for c in f[0] for v in c["env"]}

    antes, depois = variaveis(esperada), variaveis(vista)
    for (contentor, variavel), v in sorted(depois.items(), key=str):
        if antes.get((contentor, variavel)) != v and variavel in PECA_DA_VARIAVEL:
            return Achado(PECA_DA_VARIAVEL[variavel], f"{nome}/{contentor}", f"`{variavel}` mudada")
    if [c["imagem"] for c in esperada[0]] != [c["imagem"] for c in vista[0]]:
        return Achado("-", nome, "a imagem nao e a dos manifestos e do comando das imagens")
    partes = [k for k in ("command", "args", "env", "envFrom", "montagens")
              if [c.get(k) for c in esperada[0]] != [c.get(k) for c in vista[0]]]
    if esperada[1] != vista[1]:
        partes.append("volumes")
    return Achado("-", nome, "difere do manifesto versionado em: " + ", ".join(partes or ["contentores"]))


def conferir(cargas: Mapping[str, list[dict]], configmaps: list[dict], pods: list[dict],
             esperado: Versionado, base_do_facilitador: str) -> list[Achado]:
    """As pecas emuladas ou substituidas. Vazio e «nenhuma»: so entao a corrida pode ser valida.

    Cada carga do cluster compara-se, inteira, com a do mesmo nome nos manifestos; cada
    ConfigMap versionado compara-se pelo conteudo; e um Pod que nao seja de um Deployment nem
    de um passo e um achado. A variavel da Graph procura-se em qualquer ConfigMap, nas chaves
    e nos valores, e o facilitador confere-se contra a *sandbox* declarada mesmo quando o
    manifesto o traz assim.
    """
    achados: list[Achado] = []
    vistas: dict[tuple[str, str], dict] = {}
    for tipo, objectos in cargas.items():
        for o in objectos:
            vistas[(_TIPO[tipo], o["metadata"]["name"])] = o
    for (tipo, nome), o in sorted(vistas.items()):
        f = forma(o)
        if any(s in nome or s in c["imagem"] for c in f[0] for s in SIMULADORES):
            achados.append(Achado("34", nome, "um simulador da Meta corre na pilha"))
            continue
        if (tipo, nome) not in esperado.cargas:
            achados.append(Achado("-", f"{tipo}/{nome}", "uma carga fora dos manifestos versionados"))
            continue
        if f != esperado.cargas[(tipo, nome)]:
            achados.append(_nomear(nome, esperado.cargas[(tipo, nome)], f))
        for c in f[0]:
            for variavel, valor, _ in c["env"]:
                if variavel == VARIAVEL_DO_FACILITADOR and _anfitriao(valor or "") != base_do_facilitador:
                    achados.append(Achado("17", f"{nome}/{c['nome']}", "a base do facilitador nao e a sandbox declarada"))
                if variavel == VARIAVEL_DO_ADAPTADOR and (valor or "").strip().lower() != "true":
                    achados.append(Achado("16", f"{nome}/{c['nome']}", "o adaptador do facilitador nao esta ligado"))
    for chave in sorted(set(esperado.cargas) - set(vistas)):
        achados.append(Achado("-", f"{chave[0]}/{chave[1]}", "uma carga dos manifestos nao esta no cluster"))
    for mapa in configmaps:
        nome = mapa.get("metadata", {}).get("name", "?")
        dados = mapa.get("data") or {}
        if any(VARIAVEL_DA_GRAPH in f"{k}\n{v}" for k, v in dados.items()):
            achados.append(Achado("27", f"configmap/{nome}", f"`{VARIAVEL_DA_GRAPH}` num ConfigMap"))
        elif nome in esperado.configmaps and dados != esperado.configmaps[nome]:
            achados.append(Achado("-", f"configmap/{nome}", "o conteudo nao e o versionado"))
    for p in pods:
        nome = p.get("metadata", {}).get("name", "?")
        dono = (p["metadata"].get("ownerReferences") or [{}])[0].get("kind")
        imagens = [c.get("image", "") for g in ("initContainers", "containers")
                   for c in p.get("spec", {}).get(g, []) or []]
        if any(s in i for i in imagens for s in SIMULADORES):
            achados.append(Achado("34", f"pod/{nome}", "um simulador da Meta corre na pilha"))
        elif dono not in DONOS_DE_POD:
            achados.append(Achado("-", f"pod/{nome}", "um Pod que nao e de um Deployment nem de um passo"))
    return achados


def _anfitriao(valor: str) -> str:
    texto = valor.strip()
    return ((urlsplit(texto).hostname if "//" in texto else texto.split("/")[0]) or "").lower().rstrip(".")


def base_do_facilitador(raiz: Path) -> str:
    """O FQDN da *sandbox* que o `env.yaml` de `staging` declara. Sem ele, nao se confere."""
    from kamba_yaml import load_file

    dados = load_file(raiz / "infra" / "envs" / "staging" / "env.yaml")
    valor = str((dados.get("facilitador") or {}).get("proxypay_base") or "")
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", valor):
        raise Recusado("infra/envs/staging/env.yaml sem `facilitador.proxypay_base`")
    return valor


def ler_do_cluster(cluster, tipo: str) -> list[dict]:
    if tipo not in (*CARGAS, "configmaps", "pods"):
        raise ValueError(tipo)
    return json.loads(cluster.exigir("get", tipo, "-o", "json"))["items"]


def esperado_da_arvore(raiz: Path, imagens_de: Path | None, cluster) -> Versionado:
    servicos = fonte.ler(raiz)
    try:
        return versionado(raiz, aplicar.ler_imagens(raiz, imagens_de, servicos.values()), cluster)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None


def conferencia(raiz: Path, cluster, imagens_de: Path | None) -> list[dict]:
    """A conferencia inteira, lida do cluster agora."""
    achados = conferir(
        {tipo: ler_do_cluster(cluster, tipo) for tipo in CARGAS}, ler_do_cluster(cluster, "configmaps"),
        ler_do_cluster(cluster, "pods"), esperado_da_arvore(raiz, imagens_de, cluster), base_do_facilitador(raiz),
    )
    return [a.como_dict() for a in achados]


# --------------------------------------------------------------- a saude


@dataclasses.dataclass(frozen=True)
class Amostra:
    """Uma leitura dos Pods: so nomes de Deployment, contagens e identificadores de Pod."""

    prontos: dict[str, tuple[int, int]]
    reinicios: dict[str, int]
    pods: frozenset[str]
    sem_sonda: tuple[str, ...]


def amostrar(deployments: list[dict], pods: list[dict]) -> Amostra:
    """Os Pods dos passos (`Job`) nao contam: acabam, e nao sao a pilha."""
    prontos, sem_sonda = {}, []
    for d in deployments:
        nome = d["metadata"]["name"]
        prontos[nome] = (int(d.get("status", {}).get("readyReplicas") or 0), int(d["spec"].get("replicas", 1)))
        if not all(c.get("readinessProbe") for c in d["spec"]["template"]["spec"].get("containers", [])):
            sem_sonda.append(nome)
    reinicios: dict[str, int] = {}
    uids = set()
    for p in pods:
        dono = (p["metadata"].get("ownerReferences") or [{}])[0].get("kind")
        if dono != "ReplicaSet":
            continue
        servico = p["metadata"].get("labels", {}).get(gerar.NOME, "?")
        estados = p.get("status", {}).get("containerStatuses") or []
        reinicios[servico] = reinicios.get(servico, 0) + sum(int(s.get("restartCount", 0)) for s in estados)
        uids.add(p["metadata"]["uid"])
    return Amostra(prontos, reinicios, frozenset(uids), tuple(sorted(sem_sonda)))


def julgar_saude(primeira: Amostra, segunda: Amostra) -> list[str]:
    """Vazio e verde: todos prontos nas duas, zero reinicios, os mesmos Pods, e uma sonda cada."""
    falhas = []
    for nome, amostra in (("primeira", primeira), ("segunda", segunda)):
        for servico, (prontos, pedidos) in sorted(amostra.prontos.items()):
            if prontos < pedidos:
                falhas.append(f"{servico}: {prontos} de {pedidos} prontos na {nome} amostra")
    for servico, n in sorted(segunda.reinicios.items()):
        if n:
            falhas.append(f"{servico}: {n} reinicio(s)")
    if primeira.pods != segunda.pods:
        falhas.append(f"{len(primeira.pods ^ segunda.pods)} Pod(s) trocados entre as amostras")
    falhas += [f"{s}: sem sonda de prontidao, que e a prova de saude dele" for s in segunda.sem_sonda]
    if not segunda.prontos:
        falhas.append("nenhum Deployment no espaco da pilha")
    return falhas


def resumo_da_saude(primeira: Amostra, segunda: Amostra, minutos: float) -> dict:
    falhas = julgar_saude(primeira, segunda)
    if minutos < MINUTOS_DE_SAUDE:
        falhas.append(f"{minutos:.1f} min entre as amostras, e sao {MINUTOS_DE_SAUDE}")
    return {
        "deployments": len(segunda.prontos),
        "replicas_prontas": sum(p for p, _ in segunda.prontos.values()),
        "replicas_pedidas": sum(q for _, q in segunda.prontos.values()),
        "reinicios": sum(segunda.reinicios.values()),
        "pods": len(segunda.pods),
        "minutos_entre_amostras": round(minutos, 1),
        "por_servico": {
            s: {"prontos": p, "pedidos": q, "reinicios": segunda.reinicios.get(s, 0)}
            for s, (p, q) in sorted(segunda.prontos.items())
        },
        "falhas": falhas,
        "estado": "verde" if not falhas else "vermelho",
    }


# --------------------------------------------------------------- a base


class _Passo:
    """O que a `PilhaDoCluster` pede a quem a usa (como o do `db/loja_staging.py`)."""

    class Falha(RuntimeError):
        pass

    PERFIL_DO_STO: tuple[str, ...] = ()
    DO_BOOTSTRAP_SE_HOUVER: tuple[str, ...] = ()


class Pilha(aplicar.PilhaDoCluster):
    """A `PilhaDoCluster` do KAM-294, com o `Job` chamado `compra-N` e apagado no fim.

    O do `aplicar` chama-se `passo-N` e fica no cluster com o registo; aqui o registo leva
    o resumo da referencia, e o `Job` sai com ele.
    """

    PREFIXO = "compra"

    def _trabalho(self, imagem, comando, dono, memoria, redes, recursos, molde, chaves, literais=None) -> str:
        self.feitos += 1
        nome = f"{self.PREFIXO}-{self.feitos}"
        objecto = aplicar.trabalho(nome, imagem, comando, self.resolvedor, dono, memoria, redes, recursos, chaves,
                                   self.servicos["postgres"].imagem or "")
        self._cluster("delete", "job", nome, "--ignore-not-found", "--cascade=foreground", "--wait=true")
        try:
            self.cluster.aplicar([gerar.configmap_do_molde(nome, molde), objecto])
            return self._esperar(nome)
        except aplicar.Falhou as erro:
            raise self.passo.Falha(f"{erro}\n{aplicar.redigir(erro.saida)[-1500:]}") from None
        finally:
            for tipo, quem in (("job", nome), ("configmap", f"{nome}-segredos")):
                saiu = self.cluster.tentar("delete", tipo, quem, "--ignore-not-found", "--cascade=foreground")
                if saiu is None or saiu.returncode != 0:
                    print(f"compra_real: o {tipo} `{quem}` ficou no cluster: apague-o", flush=True)


FONTE = Path(__file__).with_name("base.py")


def ler_base(raiz: Path, cluster, configuracao, imagens_de: Path | None, passo: str, *args: str) -> dict:
    """`base.py` num Job na imagem da base, com as senhas dos dois papeis lidas do Secret do no."""
    servicos = fonte.ler(raiz)
    classificacao = valores_mod.Classificacao(raiz, servicos, configuracao)
    try:
        imagens = aplicar.ler_imagens(raiz, imagens_de, servicos.values())
        aplicar.exigir_valores_no_cluster(cluster, classificacao)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
    pilha = Pilha(cluster, _Passo, classificacao, imagens, servicos, resolvedor)
    saida = pilha.na_base(DA_BASE, "python", "-c", FONTE.read_text(encoding="utf-8"), passo, *args)
    try:
        return json.loads(saida.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise _Passo.Falha("o trabalho da base nao devolveu o que se esperava") from None


# ------------------------------------------------- o pagamento simulado (KAM-297)

#: O comando do pagamento simulado, **dentro** do Pod do `pay` e pelo lancador dele
#: (`services/pay/src/sandbox.ts`). La dentro estao a chave da *sandbox* (do Secret do no), a
#: base com o papel do servico e a saida de rede para a *sandbox*; daqui nao sai nenhuma das
#: tres, e o `exec` nao cria Pod nem Job que a conferencia tivesse de explicar.
NO_POD_DO_PAY = (
    "exec", "deployment/pay", "-c", "pay", "--", "/bin/sh", "/run/kamba/lancador.sh",
    "node", "services/pay/src/sandbox.ts",
)

#: Quanto espera o `exec`: tres pedidos a *sandbox* de 10 s cada, e a ligacao a base.
TEMPO_DA_SANDBOX = 180


#: O prefixo dos `outcome` do comando, e os que fecham a corrida dele.
PREFIXO_DA_SANDBOX = "sandbox_"
FINS_DA_SANDBOX = ("sandbox_pagar_", "sandbox_cancelamento_", "sandbox_recusado_", "sandbox_falhou")


def _outcomes(stdout: str) -> list[str]:
    """Os `outcome` do comando, pela ordem: as linhas do *logger* do `pay` que os levam."""
    lidos = []
    for linha in stdout.splitlines():
        try:
            objecto = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if not isinstance(objecto, dict) or objecto.get("svc") != "pay":
            continue
        outcome = objecto.get("outcome")
        if isinstance(outcome, str) and outcome.startswith(PREFIXO_DA_SANDBOX):
            lidos.append(outcome)
    return lidos


def na_sandbox(c, modo: str, *args: str) -> tuple[int, dict]:
    """O comando da *sandbox* para a loja ficticia: a saida dele e os `outcome` que registou.

    O comando corre num servico e so escreve pelo *logger* (`log_policy`, KAM-068): cada linha
    dele leva um `outcome` de vocabulario fechado (`services/pay/src/sandbox.ts`), e o ultimo e
    o desfecho. A saida e a do processo no Pod (o `kubectl exec` devolve-a): 0 o esperado, 1
    nao, 2 recusado. Sem um desfecho reconhecido, e uma falha do passo, redigida.
    """
    try:
        r = c.correr(*NO_POD_DO_PAY, modo, "--loja", base.TENANT, *args, tempo=TEMPO_DA_SANDBOX)
    except subprocess.TimeoutExpired:
        raise _Passo.Falha("o comando da sandbox passou do tempo") from None
    lidos = _outcomes(r.stdout or "")
    if not lidos or not lidos[-1].startswith(FINS_DA_SANDBOX) or r.returncode not in (0, 1, 2):
        raise _Passo.Falha(
            f"o comando da sandbox nao respondeu (kubectl saiu com {r.returncode}): "
            + aplicar.redigir((r.stderr or "")[-800:])
        )
    return r.returncode, {"outcomes": lidos}
