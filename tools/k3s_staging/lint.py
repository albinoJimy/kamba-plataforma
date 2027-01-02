"""O que os manifestos **versionados** dizem, conferido contra o compose.

Le os ficheiros, e nao o que o gerador tem na memoria. Cada funcao devolve os
desacordos, por extenso; a lista vazia e o conforme. Os canarios do
`tests/test_lint.py` mexem num objecto de cada vez e exigem o desacordo certo.
"""

from __future__ import annotations

import collections
import re
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePosixPath

from compose_prod import envoy
from compose_prod.lint import ALLOWLIST as SAIDAS_DE_PROD
from kamba_yaml import load_file
from supply_chain import arvore_yaml
from supply_chain import egress as egress_mod
from supply_chain import imagens

from . import fonte, gerar, jobs, valores, yaml_estrito
from .ambiente import AMBIENTES, STAGING, Ambiente

Objectos = dict[str, list[dict]]


class FormaDesconhecida(ValueError):
    """Um manifesto numa forma que este leitor nao sabe avaliar."""


def ler(raiz: Path, amb: Ambiente = STAGING) -> Objectos:
    """{ficheiro: objectos} dos manifestos versionados."""
    resultado: Objectos = {}
    for ficheiro in sorted((raiz / amb.manifestos).iterdir()):
        valor = yaml_estrito.ler(ficheiro.read_text(encoding="utf-8"))
        if not isinstance(valor, dict):
            raise FormaDesconhecida(f"{ficheiro.name}: nao e um objecto")
        lista = valor["items"] if valor.get("kind") == "List" else [valor]
        if not all(isinstance(o, dict) and "kind" in o and "name" in o.get("metadata", {}) for o in lista):
            raise FormaDesconhecida(f"{ficheiro.name}: um objecto sem tipo ou sem nome")
        resultado[ficheiro.name] = lista
    return resultado


def do_tipo(objectos: Objectos, tipo: str) -> Iterator[dict]:
    for lista in objectos.values():
        yield from (o for o in lista if o["kind"] == tipo)


def implantacoes(objectos: Objectos) -> dict[str, dict]:
    return {o["metadata"]["name"]: o for o in do_tipo(objectos, "Deployment")}


# ----------------------------------------------------------------- as listas


def listas(
    objectos: Objectos, no_compose: set[str], fora: Mapping[str, str], por_ligar: Mapping[str, str]
) -> list[str]:
    com_manifesto = set(implantacoes(objectos)) - {gerar.DNS}
    achados = [f"{n}: no compose, sem manifesto e fora da lista" for n in sorted(no_compose - com_manifesto - set(fora))]
    achados += [f"{n}: com manifesto, e o compose nao o tem" for n in sorted(com_manifesto - no_compose)]
    achados += [f"{n}: na lista `fora`, e tem manifesto" for n in sorted(com_manifesto & set(fora))]
    achados += [f"{n}: na lista `fora`, e o compose nao o tem" for n in sorted(set(fora) - no_compose)]
    achados += [f"{n}: na lista `por_ligar`, e nao corre" for n in sorted(set(por_ligar) - com_manifesto)]
    achados += [f"{n}: sem razao" for n, r in sorted({**fora, **por_ligar}.items()) if len(r.strip()) < 20]
    return achados


# ----------------------------------------------------------- as propriedades

#: Os tipos que este espaco tem. Outro qualquer corre fora do que aqui se confere.
TIPOS = frozenset({
    "Namespace", "NetworkPolicy", "ServiceAccount", "ClusterRole", "ClusterRoleBinding", "Service", "Deployment",
    "PersistentVolumeClaim", "ConfigMap", "CronJob",
})
VOLUMES = frozenset({"configMap", "emptyDir", "persistentVolumeClaim", "projected"})
DO_POD = frozenset({
    "automountServiceAccountToken", "containers", "dnsPolicy", "enableServiceLinks", "securityContext", "volumes",
    "shareProcessNamespace", "terminationGracePeriodSeconds", "serviceAccountName", "initContainers",
})
DO_CONTENTOR = frozenset({
    "name", "image", "imagePullPolicy", "command", "args", "env", "ports", "readinessProbe", "livenessProbe", "startupProbe",
    "resources", "securityContext", "volumeMounts",
})
_DIGEST = re.compile(r".+@sha256:[0-9a-f]{64}")


def _comuns(nome: str, implantacao: dict) -> list[str]:
    """O que vale para todo o Pod, o resolvedor incluido."""
    especificacao = implantacao["spec"]["template"]["spec"]
    achados = [f"{nome}: chave do Pod por conferir: {c}" for c in sorted(set(especificacao) - DO_POD)]
    if len(especificacao["containers"]) != 1:
        achados.append(f"{nome}: mais do que um contentor")
    contentor = especificacao["containers"][0]
    # KAM-490: um gancho pode correr comandos. So passa a espera a saida que o `saida_de` da a este servico, tal e qual.
    esperado = DO_CONTENTOR | ({"lifecycle"} if contentor.get("lifecycle") == gerar.saida_de(nome) else set())
    # KAM-653: o que liga a pagina dos gestores vem de um ConfigMap do servidor, e so ela e o porteiro dela leem um inteiro.
    if nome in gerar.DA_GESTAO and contentor.get("envFrom") == [{"configMapRef": {"name": gerar.GESTAO, "optional": True}}]:
        esperado |= {"envFrom"}
    achados += [f"{nome}: chave do contentor por conferir: {c}" for c in sorted(set(contentor) - esperado)]
    contexto = contentor.get("securityContext", {})
    do_pod = especificacao.get("securityContext", {})
    pedidos = contentor.get("resources", {}).get("requests", {})
    limites = contentor.get("resources", {}).get("limits", {})
    exigido = {
        "so de leitura": contexto.get("readOnlyRootFilesystem") is True,
        "sem novos privilegios": contexto.get("allowPrivilegeEscalation") is False,
        "capacidades retiradas": contexto.get("capabilities", {}).get("drop") == ["ALL"],
        "sem root": contexto.get("runAsNonRoot") is True and contexto.get("runAsUser", 0) > 0,
        "seccomp": contexto.get("seccompProfile") == do_pod.get("seccompProfile") == {"type": "RuntimeDefault"},
        "sem contexto a mais": set(contexto) <= {
            "readOnlyRootFilesystem", "allowPrivilegeEscalation", "capabilities", "runAsNonRoot", "runAsUser",
            "runAsGroup", "seccompProfile",
        },
        "sem porta do no": all(set(p) <= {"containerPort", "name"} for p in contentor.get("ports", [])),
        "sem ligacoes por ambiente": especificacao.get("enableServiceLinks") is False,
        # KAM-321: o unico contentor de entrada e a espera pela base, igual a dos *jobs*.
        "sem contentor de entrada a mais": especificacao.get("initContainers") in (None, [gerar.contentor_de_espera()]),
        "sonda": "readinessProbe" in contentor,
        "memoria pedida e metade do limite": bool(re.fullmatch(r"\d+Mi", limites.get("memory", "")))
        and pedidos.get("memory") == f"{gerar.pedido_de_memoria(int(limites['memory'][:-2]))}Mi",
        "limite de cpu": bool(limites.get("cpu")),
        "prazo": implantacao["spec"].get("progressDeadlineSeconds") == gerar.PRAZO,
        # O `kubelet` substitui `$(X)` num comando; nenhum nosso o usa.
        "sem $( no comando": not any("$(" in x for x in [*contentor.get("command", []), *contentor.get("args", [])]),
    }
    achados += [f"{nome}: falta {o_que}" for o_que, certo in exigido.items() if not certo]
    for volume in especificacao.get("volumes", []):
        tipo = set(volume) - {"name"}
        if not tipo <= VOLUMES:
            achados.append(f"{nome}: volume {volume['name']} de tipo {sorted(tipo)}")
    if especificacao.get("serviceAccountName") and nome != gerar.DNS:
        achados.append(f"{nome}: com conta de servico")
    if especificacao.get("automountServiceAccountToken") is not (nome == gerar.DNS):
        achados.append(f"{nome}: a credencial do cluster nao esta como devia")
    if "image" in contentor and not _DIGEST.fullmatch(contentor["image"]):
        achados.append(f"{nome}: imagem sem digest")
    return achados


def propriedades(
    objectos: Objectos, servicos: Mapping[str, fonte.Servico], amb: Ambiente = STAGING,
) -> list[str]:
    achados = [f"tipo por conferir: {o['kind']}" for x in objectos.values() for o in x if o["kind"] not in TIPOS]
    for nome, implantacao in implantacoes(objectos).items():
        achados += _comuns(nome, implantacao)
        if nome in servicos:
            achados += _como_no_compose(implantacao, servicos[nome], moldes(objectos), amb)
    for conta in do_tipo(objectos, "ClusterRole"):
        for regra in conta["rules"]:
            if set(regra["verbs"]) - {"list", "watch"} or set(regra["resources"]) - {
                "namespaces", "services", "endpointslices"
            }:
                achados.append(f"{conta['metadata']['name']}: um papel que faz mais do que ler nomes")
    for espaco in do_tipo(objectos, "Namespace"):
        if espaco["metadata"]["labels"].get("pod-security.kubernetes.io/enforce") != "restricted":
            achados.append("o espaco nao exige o perfil `restricted`")
    for servico in do_tipo(objectos, "Service"):
        if set(servico["spec"]) - {"clusterIP", "selector", "ports"}:
            achados.append(f"{servico['metadata']['name']}: um nome com mais do que nome")
    return achados


def _sonda_como(sonda: dict, servico: fonte.Servico) -> bool:
    """O GET do compose em `httpGet` quando o `kubelet` o pode fazer, e so entao; senao o comando
    do compose no fim do `exec`. Os tempos sao os do KAM-421, e as tentativas as do compose."""
    tempos = {"failureThreshold": servico.sonda_tempos["retries"], "periodSeconds": gerar.PERIODO_DA_SONDA,
              "timeoutSeconds": gerar.PRAZO_DA_SONDA}
    http = servico.sonda_http
    if http:
        return sonda == {"httpGet": {"path": http[0], "port": http[1]}} | tempos
    comando = sonda.get("exec", {}).get("command", [])
    return (
        set(sonda) == {"exec", *tempos}
        and tuple(comando[len(comando) - len(servico.sonda):]) == servico.sonda
        and all(sonda[k] == v for k, v in tempos.items())
    )


def _arranque_como(sonda: dict | None, servico: fonte.Servico, amb: Ambiente) -> bool:
    """So nos servicos com `httpGet`, com o mesmo GET da de prontidao, e com o prazo que nao reinicia um arranque lento.
    Duas excepcoes: a entrada (KAM-490), um `exec` que confere tambem a rede do Pod, e o antivirus (KAM-531), que
    pergunta o mesmo que a de prontidao."""
    if servico.nome == gerar.BORDA_SERVICO:
        return sonda == {"exec": {"command": gerar.arranque_da_entrada(amb)}, "failureThreshold": gerar.TENTATIVAS_DO_ARRANQUE,
                         "periodSeconds": gerar.PERIODO_DO_ARRANQUE, "timeoutSeconds": gerar.PRAZO_DA_SONDA}
    if servico.nome == gerar.ANTIVIRUS:
        return sonda == {"exec": {"command": list(servico.sonda)}, "failureThreshold": gerar.TENTATIVAS_DO_ARRANQUE,
                         "periodSeconds": gerar.PERIODO_DO_ARRANQUE, "timeoutSeconds": gerar.PRAZO_DA_SONDA}
    http = servico.sonda_http
    if not http:
        return sonda is None
    return sonda == {"failureThreshold": gerar.TENTATIVAS_DO_ARRANQUE, "httpGet": {"path": http[0], "port": http[1]},
                     "periodSeconds": gerar.PERIODO_DO_ARRANQUE, "timeoutSeconds": gerar.PRAZO_DA_SONDA}


def moldes(objectos: Objectos) -> dict[str, str]:
    return {o["metadata"]["name"]: o.get("data", {}).get("segredos.env", "") for o in do_tipo(objectos, "ConfigMap")}


def _segredo_como(fontes: list, nome: str, molde: str | None, amb: Ambiente = STAGING) -> bool:
    """O molde do servico, as chaves que ele le e mais nenhuma, e o lancador de `prod`."""
    if molde is None or len(fontes) not in (2, 3, 4, 5):
        return False
    if fontes[0] != ("configMap", {"name": f"{nome}-segredos"}) or fontes[-1] != ("configMap", {"name": "lancador"}):
        return False
    lidas = set(re.findall(rf"read -r (\w+) < {re.escape(valores.PASTA)}/(\w+)", molde))
    if any(a != b for a, b in lidas):
        return False
    nomes = sorted(a for a, _ in lidas)
    # KAM-577: a chave anterior de uma troca vem de outro Secret, opcional; as outras nunca o sao.
    das_trocas = [n for n in nomes if amb.vem_das_trocas(n)]

    def fonte_de(chaves: list[str], segredo: str, **resto: bool) -> list:
        itens = [{"key": n, "path": f"valores/{n}"} for n in chaves]
        return [("secret", {"items": itens, "name": segredo, **resto})] if chaves else []

    # KAM-653: a que se usa se la estiver vem do mesmo Secret, mas a falta dela nao prende o Pod.
    se_houver = [n for n in nomes if n in valores.OPCIONAIS]
    certas = [n for n in nomes if n not in das_trocas and n not in se_houver]
    esperadas = fonte_de(se_houver, amb.segredo, optional=True) + fonte_de(certas, amb.segredo) + fonte_de(
        das_trocas, amb.segredo_das_trocas, optional=True)
    return [(t, {**s, "items": sorted(s.get("items", []), key=lambda i: i["key"])}) for t, s in fontes[1:-1]] == esperadas


def _como_no_compose(
    implantacao: dict, servico: fonte.Servico, moldes_: Mapping[str, str], amb: Ambiente = STAGING,
) -> list[str]:
    nome = servico.nome
    modelo = implantacao["spec"]["template"]
    especificacao = modelo["spec"]
    contentor = especificacao["containers"][0]
    contexto = contentor.get("securityContext", {})
    limites = contentor.get("resources", {}).get("limits", {})
    ambiente = {e["name"]: e.get("value") for e in contentor.get("env", [])}
    esperado = {
        k: amb.literais[(nome, k)][1] if (nome, k) in amb.literais else v for k, v in servico.literais.items()
    }
    # Uma montagem sem volume da um volume vazio, e o «uma montagem por volume» acusa-a.
    volumes = collections.defaultdict(dict, {v["name"]: v for v in especificacao.get("volumes", [])})
    fontes = [x for f in volumes.get("segredos", {}).get("projected", {}).get("sources", []) for x in f.items()]
    marca = volumes.get(gerar.GATILHO, {}).get("configMap")
    montagens = contentor.get("volumeMounts", [])
    por_volume = {m["name"]: m for m in montagens}
    origens = {d: o for o, d, _ in servico.volumes}
    exigido = {
        "o compose endurece-o": servico.so_de_leitura and servico.sem_novos_privilegios and servico.retira == ("ALL",),
        "a imagem": contentor.get("image") == servico.imagem
        and implantacao["metadata"].get("annotations", {}).get(gerar.ORIGEM) == servico.dockerfile,
        "o utilizador": (contexto.get("runAsUser"), contexto.get("runAsGroup")) == (servico.uid, servico.gid),
        "as capacidades dadas": tuple(contexto.get("capabilities", {}).get("add", ())) == servico.acrescenta,
        "a memoria": limites.get("memory") == f"{servico.memoria_mib}Mi",
        "o cpu": limites.get("cpu") == f"{round(float(servico.cpus) * 1000)}m",
        "as replicas": implantacao["spec"].get("replicas") == servico.replicas,
        "a troca": implantacao["spec"].get("strategy") == gerar.troca(servico),
        "o prazo de saida": especificacao.get("terminationGracePeriodSeconds") == servico.prazo_de_saida,
        "o ambiente": ambiente == esperado,
        "a entrada": tuple(contentor.get("command", ())) == servico.entrada,
        "o comando": tuple(contentor.get("args", ()))
        == tuple(amb.comandos.get((nome, x), x) for x in servico.comando or ()),
        "o segredo por ficheiro": (
            _segredo_como(fontes, nome, moldes_.get(f"{nome}-segredos"), amb)
            if servico.com_lancador else "segredos" not in volumes
        ),
        # O volume **e** a montagem: um volume que ninguem monta nao trava o Pod.
        "a espera pela base": (marca, por_volume.get(gerar.GATILHO)) == (
            ({"name": gerar.MARCA, "optional": False},
             {"mountPath": gerar.GATILHO_EM, "name": gerar.GATILHO, "readOnly": True})
            if gerar.espera_pela_base(servico) else (None, None)
        ),
        # KAM-321: quem espera pela marca espera tambem pelas regras de rede do Pod novo.
        "a espera pela rede": especificacao.get("initContainers")
        == ([gerar.contentor_de_espera()] if gerar.espera_pela_base(servico) else None),
        "a montagem dos segredos": por_volume.get("segredos") == (
            {"mountPath": "/run/kamba", "name": "segredos", "readOnly": True} if servico.com_lancador else None
        ) and volumes.get("segredos", {}).get("projected", {}).get("defaultMode", 0o440) == 0o440,
        "o contexto do Pod": especificacao.get("securityContext") == {
            "fsGroup": servico.gid, "runAsNonRoot": True, "seccompProfile": {"type": "RuntimeDefault"},
        } | ({"supplementalGroups": list(servico.grupos)} if servico.grupos else {}),
        "a sonda": _sonda_como(contentor.get("readinessProbe", {}), servico),
        "a sonda de arranque": _arranque_como(contentor.get("startupProbe"), servico, amb),
        "a saida": contentor.get("lifecycle") == gerar.saida_de(nome),
        "os pedidos de volume": all(
            v["persistentVolumeClaim"]["claimName"] == n for n, v in volumes.items() if "persistentVolumeClaim" in v
        ),
        "as redes": {x.removeprefix(gerar.REDE) for x in modelo["metadata"]["labels"] if x.startswith(gerar.REDE)}
        == (set() if nome == gerar.PROXY else set(servico.redes) - {"edge"}),
        "a resolucao de nomes": especificacao.get("dnsPolicy") == ("Default" if nome == gerar.PROXY else "None"),
        "as pastas em memoria": {
            (m["mountPath"], volumes[m["name"]]["emptyDir"].get("medium"), volumes[m["name"]]["emptyDir"].get("sizeLimit"))
            for m in montagens if "emptyDir" in volumes[m["name"]]
        } == {(c, "Memory", t) for c, t in servico.tmpfs},
        "os volumes": {
            (m["name"], m["mountPath"], m.get("readOnly", False))
            for m in montagens if "persistentVolumeClaim" in volumes[m["name"]]
        } == {(o, d, r) for o, d, r in servico.volumes if not o.startswith(".")},
        "os ficheiros": {
            (m["mountPath"], m.get("readOnly", False))
            for m in montagens if "configMap" in volumes[m["name"]] and m["name"] != gerar.GATILHO
        } == {(d, True) for o, d, _ in servico.volumes if o.startswith(".")}
        | ({(gerar.PASTA_DA_GESTAO, True)} if nome in gerar.DA_GESTAO else set()),
        # KAM-653: a lista de quem entra e do servidor; sem ela a pagina arranca, e nao deixa entrar ninguem.
        "a lista das pessoas": volumes.get("pessoas", {}) == (
            {"configMap": {"name": gerar.PESSOAS_DA_GESTAO, "optional": True}, "name": "pessoas"}
            if nome in gerar.DA_GESTAO else {}),
        "uma montagem por volume": len(por_volume) == len(montagens)
        and set(por_volume) == {v["name"] for v in especificacao.get("volumes", [])},
        "um ficheiro so": all(
            PurePosixPath(origens.get(m["mountPath"], "")).name == m["subPath"] for m in montagens if "subPath" in m
        ),
    }
    return [f"{nome}: nao e como no compose: {o_que}" for o_que, certo in exigido.items() if not certo]


# -------------------------------------------------------------- os caminhos

Porta = tuple[int, str]
#: Um lado de uma ligacao: (espaco, etiquetas), ou `None` para o mundo la fora.
Lado = tuple[str, Mapping[str, str]] | None
FORA: dict[str, Lado] = {
    "mundo": None,
    "traefik": ("kube-system", {gerar.NOME: "traefik"}),
    "traefik-gestao": ("kube-system", {gerar.NOME: gerar.TRAEFIK_DA_GESTAO}),
    "kube-system": ("kube-system", {gerar.NOME: "outro"}),
    "default": ("default", {gerar.NOME: "traefik"}),
}
#: Um Pod deste espaco que ninguem previu: so ele mostra que o resto esta negado.
IMPREVISTO = "imprevisto"
#: Os passos da base, com as etiquetas que o `aplicar` lhes da.
PASSOS = {"passo na base": ("data",), "passo num servico": ("app", "data")}
#: Uma porta que nenhuma politica nomeia, e os protocolos que uma pode deixar passar.
QUALQUER = 4321
PROTOCOLOS = ("TCP", "UDP", "SCTP")


def _casa(selector: dict, rotulos: Mapping[str, str]) -> bool:
    if set(selector) - {"matchLabels", "matchExpressions"}:
        raise FormaDesconhecida(f"selector: {sorted(selector)}")
    for expressao in selector.get("matchExpressions", []):
        if expressao["operator"] != "NotIn":
            raise FormaDesconhecida(f"operador: {expressao['operator']}")
        if rotulos.get(expressao["key"]) in expressao["values"]:
            return False
    return all(rotulos.get(k) == v for k, v in selector.get("matchLabels", {}).items())


def _portas(regra: dict, universo: frozenset[Porta]) -> frozenset[Porta]:
    if "ports" not in regra:
        return universo
    for p in regra["ports"]:
        if set(p) != {"port", "protocol"} or type(p["port"]) is not int or p["protocol"] not in PROTOCOLOS:
            raise FormaDesconhecida(f"porta: {p}")
    return frozenset((p["port"], p["protocol"]) for p in regra["ports"])


def _e_o_par(regra: dict, chave: str, outro: Lado, amb: Ambiente = STAGING) -> bool:
    if set(regra) - {chave, "ports"}:
        raise FormaDesconhecida(f"regra: {sorted(regra)}")
    if chave not in regra:
        return True
    for par in regra[chave]:
        if not par or set(par) - {"podSelector", "namespaceSelector", "ipBlock"}:
            raise FormaDesconhecida(f"par: {sorted(par)}")
        if "ipBlock" in par:
            # Um so bloco se sabe ler: a Internet sem as redes privadas, onde os Pods vivem.
            if par != {"ipBlock": {"cidr": "0.0.0.0/0", "except": list(gerar.PRIVADAS)}}:
                raise FormaDesconhecida(f"bloco de enderecos: {par['ipBlock']}")
            if outro is None:
                return True
            continue
        if outro is None:
            continue
        espaco, rotulos = outro
        if "namespaceSelector" in par:
            no_espaco = _casa(par["namespaceSelector"], {"kubernetes.io/metadata.name": espaco})
        else:
            no_espaco = espaco == amb.espaco
        if no_espaco and _casa(par.get("podSelector", {}), rotulos):
            return True
    return False


def _deixa(
    politicas: list[dict], sai: bool, eu: Mapping[str, str], outro: Lado, universo: frozenset[Porta],
    amb: Ambiente = STAGING,
) -> frozenset[Porta]:
    tipo, regra_de, par = ("Egress", "egress", "to") if sai else ("Ingress", "ingress", "from")
    minhas = [p for p in politicas if tipo in p["policyTypes"] and _casa(p["podSelector"], eu)]
    if not minhas:
        return universo
    abertas: frozenset[Porta] = frozenset()
    for politica in minhas:
        for regra in politica.get(regra_de, []):
            if _e_o_par(regra, par, outro, amb):
                abertas |= _portas(regra, universo)
    return abertas


Caminho = tuple[str, str, int, str]


def _politicas(objectos: Objectos) -> list[dict]:
    especificacoes = [o["spec"] for o in do_tipo(objectos, "NetworkPolicy")]
    for e in especificacoes:
        if set(e) - {"podSelector", "policyTypes", "ingress", "egress"}:
            raise FormaDesconhecida(f"politica: {sorted(e)}")
    return especificacoes


def universo(objectos: Objectos) -> frozenset[Porta]:
    """As portas que as politicas versionadas nomeiam, e uma que nenhuma nomeia."""
    nomeadas = {
        p["port"] for e in _politicas(objectos) for k in ("ingress", "egress") for r in e.get(k, [])
        for p in r.get("ports", []) if type(p.get("port")) is int
    }
    return frozenset((p, x) for p in nomeadas | {QUALQUER} for x in PROTOCOLOS)


def caminhos(objectos: Objectos, amb: Ambiente = STAGING) -> set[Caminho]:
    """Quem chega a quem, e a que porta, pelo que as politicas versionadas dizem."""
    politicas = _politicas(objectos)
    portas = universo(objectos)
    pods = {n: i["spec"]["template"]["metadata"]["labels"] for n, i in implantacoes(objectos).items()}
    pods[IMPREVISTO] = {gerar.NOME: IMPREVISTO}
    pods |= {n: gerar.etiquetas("passo-1", redes_, False) for n, redes_ in PASSOS.items()}
    lados: dict[str, Lado] = {n: (amb.espaco, r) for n, r in pods.items()} | FORA
    sai = {(a, b): _deixa(politicas, True, pods[a], lados[b], portas, amb) for a in pods for b in lados if a != b}
    entra = {(a, b): _deixa(politicas, False, pods[b], lados[a], portas, amb) for a in lados for b in pods if a != b}
    return {
        (a, b, *porta)
        for a, b in sai.keys() | entra.keys()
        for porta in sai.get((a, b), portas) & entra.get((a, b), portas)
    }


def caminhos_do_compose(
    servicos: Mapping[str, fonte.Servico], saem: set[str], portas: frozenset[Porta], amb: Ambiente = STAGING
) -> set[Caminho]:
    """O que as redes do compose deixam, com as seis diferencas fechadas.

    1. o `proxy-saida` so recebe de quem tem destinos na lista dele, e so na porta dele;
       no compose, qualquer servico da rede `app` chegava la;
    2. a rede `edge` era a rota para fora, e aqui e so do `proxy-saida`: a borda nao sai,
       e nao fala com ele;
    3. o resolvedor de nomes, que no compose e do Docker;
    4. a entrada da borda vem so do Traefik, em vez de uma porta publicada;
    5. o `proxy-saida` chega ao Traefik, que e a nossa entrada publica (KAM-522);
    6. a pagina dos gestores recebe do Traefik dela, que so escuta na rede privada, e nunca do publico (KAM-653).

    Um passo da base fala com as redes do servico que o leva, e nunca sai.
    """
    dentro = {n: set(s.redes) - {"edge"} for n, s in servicos.items() if n != gerar.PROXY}
    dentro |= {n: set(r) for n, r in PASSOS.items()}
    resultado: set[Caminho] = {
        (a, b, *p) for a in dentro for b in dentro if a != b and dentro[a] & dentro[b] for p in portas
    }
    resultado |= {(n, gerar.PROXY, envoy.PORTA, "TCP") for n in saem & set(servicos)}
    resultado |= {("traefik", gerar.BORDA_SERVICO, 8443, "TCP"), (gerar.PROXY, "mundo", 443, "TCP")}
    if amb.saidas:
        resultado |= {(gerar.PROXY, "mundo", int(porta), "TCP") for _, porta, _ in OUTRAS_SAIDAS}
    resultado |= {(gerar.PROXY, "traefik", gerar.PORTA_DO_TRAEFIK, "TCP")}
    if gerar.GESTAO in servicos:
        resultado |= {("traefik-gestao", gerar.GESTAO, gerar.PORTA_DA_GESTAO, "TCP")}
    for x in ("TCP", "UDP"):
        resultado |= {(n, gerar.DNS, 1053, x) for n in (*dentro, IMPREVISTO)}
        # So o proxy resolve nomes de fora, no resolvedor do no, que nao se sabe onde esta.
        resultado |= {(gerar.PROXY, o, 53, x) for o in FORA}
    return resultado


def redes(
    objectos: Objectos, servicos: Mapping[str, fonte.Servico], saem: set[str], amb: Ambiente = STAGING,
) -> list[str]:
    real, esperado = caminhos(objectos, amb), caminhos_do_compose(servicos, saem, universo(objectos), amb)

    def dizer(c: Caminho) -> str:
        return f"{c[0]} -> {c[1]}:{c[2]}/{c[3]}"

    return [f"aberto a mais: {dizer(c)}" for c in sorted(real - esperado)] + [
        f"fechado a mais: {dizer(c)}" for c in sorted(esperado - real)
    ]


# --------------------------------------------------------------- as saidas


#: As saidas que nao sao a 443 por https, uma a uma: `(fqdn, porta, protocolo)`. Cada uma e decisao do fundador.
#: KAM-580: o servidor da caixa que manda o codigo de entrada, por SMTP com TLS desde o inicio.
OUTRAS_SAIDAS = frozenset({("smtp.gmail.com", "465", "smtps")})


def saidas(raiz: Path, servicos: Mapping[str, fonte.Servico], dados: dict | None = None) -> list[str]:
    """A lista deste ambiente contra o que os servicos declaram, nos dois sentidos."""
    dados = load_file(raiz / gerar.SAIDAS) if dados is None else dados
    achados = [] if dados.get("por_omissao") == "negar" else ["a lista de saidas nao nega por omissao"]
    declarados = {f for n, d in fonte.destinos(raiz).items() if n in servicos and n != gerar.PROXY for f in d}
    abertos = {str(d["fqdn"]): d for d in dados.get("destinos") or []}
    fechados = {str(d["fqdn"]): str(d.get("razao") or "") for d in dados.get("sem_destino") or []}
    achados += [f"{f}: aberto, e nenhum servico o declara" for f in sorted(set(abertos) - declarados)]
    achados += [f"{f}: fechado, e nenhum servico o declara" for f in sorted(set(fechados) - declarados)]
    achados += [f"{f}: declarado, sem destino e sem razao" for f in sorted(declarados - set(abertos) - set(fechados))]
    achados += [f"{f}: aberto e fechado ao mesmo tempo" for f in sorted(set(abertos) & set(fechados))]
    achados += [f"{f}: sem razao" for f, r in sorted(fechados.items()) if len(r) < 20]
    achados += [
        f"{f}: so a 443, e por https" for f, d in sorted(abertos.items())
        if (str(d.get("porta")), d.get("protocolo")) != ("443", "https")
        and (f, str(d.get("porta")), d.get("protocolo")) not in OUTRAS_SAIDAS
    ]
    achados += [f"{f}: nao e um nome" for f in sorted(abertos) if not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]+", f)]
    return achados


# ----------------------------------------- as flags, e o que cada uma precisa


#: O que uma flag ligada pede para a capacidade existir. As duas falharam no primeiro telefone, a 2026-12-26, com
#: todas as medicoes verdes: a flag estava ligada, e faltava a saida da media (KAM-384) ou o AGR no painel (KAM-507).
#: `valor`: o que a liga, se nao for `ligada`. `variaveis`: (servico, variavel), sempre com valor.
#: `flags`: ligadas tambem. `saidas`: abertas no proxy.
PEDE: dict[str, dict] = {
    "KAMBA_CONFIRMAR_NO_PAINEL": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_COM_INTERNO_URL"), ("onboarding-web", "ONBOARDING_APP_DB_URL"),
            ("onboarding-web", "KAMBA_AGR_URL"), ("onboarding-web", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
            ("agr", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
        ),
        "flags": (("agr", "KAMBA_CONFIRMAR_NO_PAINEL"), ("onboarding-web", "KAMBA_CONFIRMAR_NO_PAINEL")),
    },
    # KAM-614: a pagina so pede uma imagem com o AGR montado, e e o AGR que a confere.
    "KAMBA_FOTO_DO_PRODUTO": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_COM_INTERNO_URL"), ("onboarding-web", "ONBOARDING_APP_DB_URL"),
            ("onboarding-web", "KAMBA_AGR_URL"), ("onboarding-web", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
            ("agr", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
        ),
        "flags": (("agr", "KAMBA_FOTO_DO_PRODUTO"), ("onboarding-web", "KAMBA_FOTO_DO_PRODUTO")),
    },
    # KAM-580: sem a saida, o codigo por email falhava sempre, e so se via no registo.
    "KAMBA_CODIGO_POR_EMAIL": {"saidas": ("smtp.gmail.com",)},
    # KAM-098: a pagina de encerrar a loja. A ligacao e o certificado vao por email, e o certificado pede-o o lote.
    "KAMBA_SAIDA_DA_LOJA": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_LOTE_INTERNO_URL"), ("onboarding-web", "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"),
            ("onboarding-web", "ONBOARDING_APP_DB_URL"), ("onboarding-web", "ONBOARDING_ORIGEM"),
            *(("onboarding-lote", v) for v in (
                "KAMBA_ONBOARDING_WEB_URL", "LOTE_INTERNO_PORT", "LOTE_INTERNO_HOST",
                "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN", "KAMBA_STORAGE_ENDPOINT", "KAMBA_STORAGE_BUCKET",
            )),
        ),
        "flags": (
            ("onboarding-web", "KAMBA_SAIDA_DA_LOJA"), ("onboarding-lote", "KAMBA_SAIDA_DA_LOJA"),
            ("onboarding-web", "KAMBA_CODIGO_POR_EMAIL"),
        ),
    },
    # KAM-526: a resposta do Assistente so aparece depois de o lote a dar por entregue.
    "KAMBA_ASSISTENTE_NO_PAINEL": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_COM_INTERNO_URL"), ("onboarding-web", "ONBOARDING_APP_DB_URL"),
            ("onboarding-web", "KAMBA_AGR_URL"), ("onboarding-web", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
            ("agr", "KAMBA_SECRET_AGR_PAINEL_TOKEN"),
        ),
        "flags": (("agr", "KAMBA_ASSISTENTE_NO_PAINEL"), ("onboarding-web", "KAMBA_ASSISTENTE_NO_PAINEL")),
    },
    # O ficheiro le-o o lote, pela rota interna; a pagina da conta usa a ligacao do `kamba_identity`.
    "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_LOTE_INTERNO_URL"), ("onboarding-web", "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"),
            ("onboarding-web", "ONBOARDING_APP_DB_URL"), ("onboarding-web", "ONBOARDING_IDENTITY_DB_URL"),
            ("onboarding-lote", "LOTE_INTERNO_PORT"), ("onboarding-lote", "LOTE_INTERNO_HOST"),
            ("onboarding-lote", "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"), ("onboarding-lote", "ONBOARDING_ORIGEM"),
        ),
        "flags": (
            *((s, "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA") for s in ("agr", "worker-canal-entrada", "onboarding-web", "onboarding-lote")),
            ("worker-canal-entrada", "KAMBA_IMAGEM_DO_CLIENTE"), ("onboarding-web", "KAMBA_CONFIRMAR_NO_PAINEL"),
        ),
        "saidas": ("lookaside.fbsbx.com",),
    },
    # KAM-531: a pagina recebe, o lote abre e decide. Em `prod` pede tambem o parecer e o prazo de guarda (KAM-104).
    "KAMBA_DOCUMENTOS_DA_LOJA": {
        "variaveis": (
            ("onboarding-web", "ONBOARDING_LOTE_INTERNO_URL"), ("onboarding-web", "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN"),
            ("onboarding-web", "ONBOARDING_APP_DB_URL"),
            *(("onboarding-lote", v) for v in (
                "KAMBA_CONVERSOR_URL", "KAMBA_ANTIVIRUS", "KAMBA_ONBOARDING_WEB_URL", "LOTE_INTERNO_PORT", "LOTE_INTERNO_HOST",
                "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA", "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT",
                "KAMBA_SECRET_ONBOARDING_LOTE_TOKEN", "KAMBA_STORAGE_ENDPOINT", "KAMBA_STORAGE_BUCKET",
            )),
        ),
        "servicos": ("conversor", "antivirus"),
        "so_prod": (("onboarding-lote", "KAMBA_DOCUMENTOS_PARECER"), ("onboarding-lote", "KAMBA_DOCUMENTOS_DIAS_DE_GUARDA")),
        "saidas": ("database.clamav.net",),
        "flags": (("onboarding-web", "KAMBA_DOCUMENTOS_DA_LOJA"), ("onboarding-lote", "KAMBA_DOCUMENTOS_DA_LOJA")),
    },
    # KAM-444: chega-se la pela pagina dos documentos, e sem a base o servico nao a monta.
    "KAMBA_CONTRATOS_DA_LOJA": {
        "variaveis": (("onboarding-web", "ONBOARDING_APP_DB_URL"),),
        "flags": (("onboarding-web", "KAMBA_DOCUMENTOS_DA_LOJA"),),
    },
    "COM_SEGUNDA_PESSOA": {"valor": "1", "variaveis": (("onboarding-web", "ONBOARDING_IDENTITY_DB_URL"),)},
    "KAMBA_IMAGEM_DO_CLIENTE": {"saidas": ("lookaside.fbsbx.com",)},
}


def _tem_sempre_valor(servico: fonte.Servico, chave: str, c: valores.Classificacao) -> bool:
    """`False` para o que pode chegar vazio: ausente, ou opcional e sem ninguem que o gere."""
    if chave in servico.literais:
        return servico.literais[chave].strip() != ""
    if chave not in servico.do_deploy:
        return False
    if (servico.nome, chave) in c.exigidas:
        return True

    def dado(nome: str, op: str, resto: str) -> bool:
        if op.endswith("?") or (op == ":-" and resto.strip()) or c.configuracao.valores.get(nome):
            return True
        return c.base.get(nome, ("", ""))[0] in ("gerado", "do_no")

    return all(dado(*i) for i in valores.interpolados(servico.do_deploy[chave]))


def flags(raiz: Path, servicos: Mapping[str, fonte.Servico], c: valores.Classificacao, abertos: set[str]) -> list[str]:
    """Uma flag ligada sem aquilo de que precisa promete ao cliente ou ao dono o que nao ha."""

    def ligada(servico: fonte.Servico, flag: str) -> bool:
        # Uma flag que venha do cofre pode vir ligada: conta como ligada.
        return servico.literais.get(flag, "") == PEDE[flag].get("valor", "ligada") or flag in servico.do_deploy

    achados: list[str] = []
    for flag, pede in PEDE.items():
        if not any(ligada(s, flag) for s in servicos.values()):
            continue
        achados += [
            f"{flag}: ligada, e `{s}` pode ficar sem `{v}`" for s, v in pede.get("variaveis", ())
            if s not in servicos or not _tem_sempre_valor(servicos[s], v, c)
        ]
        if c.configuracao.ambiente.nome == "prod":
            achados += [
                f"{flag}: ligada em prod, e `{s}` pode ficar sem `{v}`" for s, v in pede.get("so_prod", ())
                if s not in servicos or not _tem_sempre_valor(servicos[s], v, c)
            ]
        achados += [f"{flag}: ligada, e falta o servico `{s}`" for s in pede.get("servicos", ()) if s not in servicos]
        achados += [
            f"{flag}: ligada, e `{s}` nao liga a `{f}`" for s, f in pede.get("flags", ())
            if s not in servicos or not ligada(servicos[s], f)
        ]
        achados += [f"{flag}: ligada, e a saida para {f} esta fechada" for f in pede.get("saidas", ()) if f not in abertos]
    return achados


# ----------------------------------------------------- `prod` e os ficheiros


def proprios(raiz: Path) -> set[str]:
    """Os ficheiros que o compose de `prod` nao pode ler: os so de `staging` e os do cluster."""
    pastas = ("infra/k3s", "infra/compose/staging", "infra/envs/staging")
    return {
        f.relative_to(raiz).as_posix() for p in pastas for f in (raiz / p).rglob("*") if f.is_file()
    } | {fonte.COMPOSE}


def refere(compose: str, ficheiros: set[str]) -> list[str]:
    """Onde o compose nomeia um ficheiro destes, ou monta uma pasta que os traz.

    Duas leituras: a do texto, fora dos comentarios, que apanha qualquer chave; e a dos
    volumes, que apanha a pasta-mae (`./`, `..`) e recusa uma origem com uma omissao, porque
    essa so se sabe na maquina de quem a corre.
    """
    pastas = {str(p) for f in ficheiros for p in PurePosixPath(f).parents if len(p.parts) >= 2}
    # Estas duas tem tambem o que e de todos os ambientes: nomea-las nao chega, monta-las sim.
    alvos = {x.lower() for x in ficheiros | pastas} - {"infra/compose", "infra/envs"}
    achados = []
    for linha in compose.splitlines():
        if linha.lstrip().startswith("#"):
            continue
        for palavra in re.findall(r"[\w./-]+", linha.lower()):
            # `${X:-.}/staging/x`: o que se segue a chaveta le-se como se fosse daqui.
            caminho = gerar.relativo(palavra.lstrip("/")) if "}/" in linha else (
                gerar.relativo(palavra) if not palavra.startswith("/") else palavra
            )
            if caminho in alvos or any(caminho.endswith("/" + a) for a in alvos):
                achados.append(linha.strip())
                break
    return achados + [f"volume: {o}" for o in _origens(compose) if _traz(o, ficheiros)]


def _origens(compose: str) -> list[str]:
    documento = arvore_yaml.ler(compose)
    topo = documento.mapa(documento.raiz)
    origens = []
    for no in documento.mapa(topo["services"]).values() if "services" in topo else ():
        volumes = documento.mapa(no).get("volumes")
        for item in documento.resolver(volumes).filhos if volumes is not None else ():
            item = documento.resolver(item)
            if item.filhos:
                origens.append(documento.mapa(item)["source"].texto())
            else:
                # A origem acaba no primeiro `:` fora de uma chaveta.
                origens.append(re.match(r"(?:\$\{[^}]*\}|[^:])+", item.texto())[0])
    return origens


def _traz(origem: str, ficheiros: set[str]) -> bool:
    if "${" in origem:
        return re.fullmatch(r"\$\{\w+:\?[^}]*\}(/[\w.-]+)+", origem) is None or "/.." in origem
    if origem in ("/", "~"):
        return True
    if not origem.startswith((".", "/", "~")):
        return False
    caminho = PurePosixPath(gerar.relativo(origem)) if origem.startswith(".") else PurePosixPath(origem)
    return any(caminho == PurePosixPath(f) or caminho in PurePosixPath(f).parents for f in ficheiros)


# --------------------------------------------- a porta da Internet (KAM-581)

INSTALACAO = "infra/k3s/instalacao/manifestos"
ESPACO_DA_ENTRADA = "kamba-entrada"
#: Quem o Traefik e para a API: a conta dele, e os grupos em que ela entra sem ninguem a nomear.
_CONTA_DO_TRAEFIK = ("kube-system", "traefik")
_GRUPOS_DO_TRAEFIK = {"system:serviceaccounts", "system:serviceaccounts:kube-system", "system:authenticated"}
#: As duas entradas: o que cada uma publica no servidor, e a classe de rotas que monta.
_ENTRADAS_DO_TRAEFIK = {
    "traefik": ({("", "@PORTA_HTTP@"), ("", "@PORTA_DA_ENTRADA@")}, ["traefik"]),
    "traefik-gestao": ({("10.90.0.1", "8443")}, ["traefik-gestao"]),
}
#: O que a conta le em todo o cluster. Nada disto tem um valor.
_LE_NO_CLUSTER = {"nodes", "ingressclasses"}
#: O que o espaco da entrada pode ter nos manifestos: a rota, o caminho ate a borda, a regra de rede e o papel.
_DA_ENTRADA = {"Service", "EndpointSlice", "Ingress", "NetworkPolicy", "Role", "RoleBinding"}


def _simples(documento: arvore_yaml.Documento, no: arvore_yaml.No) -> object:
    no = documento.resolver(no)
    if no.e_lista():
        return [_simples(documento, x) for x in no.filhos]
    if no.filhos:
        return {k: _simples(documento, v) for k, v in documento.mapa(no).items()}
    texto = no.texto()
    if texto.startswith("["):
        return [x.strip().strip("\"'") for x in texto.strip("[]").split(",") if x.strip()]
    return texto


def instalados(raiz: Path) -> Objectos:
    """{ficheiro: objectos} do que o `instalar.sh` poe no cluster, com os moldes por preencher, as contas do `puxar` e do `medir`, e as pilhas."""
    objectos: Objectos = {}
    for ficheiro in [*sorted((raiz / INSTALACAO).glob("*.yaml")), *sorted((raiz / "infra/k3s/release").glob("*.yaml"))]:
        documento = arvore_yaml.ler(ficheiro.read_text(encoding="utf-8"))
        lido = _simples(documento, documento.raiz)
        lista = lido.get("items") if isinstance(lido, dict) and lido.get("kind") == "List" else [lido]
        if not isinstance(lista, list) or not all(isinstance(o, dict) and "kind" in o and "metadata" in o for o in lista):
            raise FormaDesconhecida(f"{ficheiro.name}: nao se leem os objectos")
        objectos[ficheiro.name] = lista
    return objectos | {f"{a.nome}/{f}": lista for a in AMBIENTES for f, lista in ler(raiz, a).items()}


def porta_da_internet(ficheiros: Objectos) -> list[str]:
    """O Traefik so le Secrets no espaco da entrada, e esse espaco nao tem nada da pilha (KAM-581).

    Quem tomasse o processo exposto a Internet lia o que a conta dele le. Segue-se cada ligacao de papeis que o
    apanhe, pelo nome ou por um grupo, e nao so a que se chama `kamba-traefik`.
    """
    achados: list[str] = []
    objectos = [o for lista in ficheiros.values() for o in lista]
    # Um papel sem regras aqui e um que a API preenche (`aggregationRule`): conta como nao conhecido.
    papeis = {(o["kind"], o["metadata"].get("namespace", ""), o["metadata"]["name"]): o["rules"]
              for o in objectos if o["kind"] in ("Role", "ClusterRole") and o.get("rules") and "aggregationRule" not in o}

    def apanha(sujeito: dict) -> bool:
        if sujeito.get("kind") == "Group":
            return sujeito.get("name") in _GRUPOS_DO_TRAEFIK
        return sujeito.get("name") == ":".join(("system:serviceaccount", *_CONTA_DO_TRAEFIK)) or (
            sujeito.get("namespace"), sujeito.get("name")) == _CONTA_DO_TRAEFIK

    ligado = False
    for o in objectos:
        if o["kind"] not in ("RoleBinding", "ClusterRoleBinding") or not any(apanha(s) for s in o.get("subjects") or []):
            continue
        nome, espaco = o["metadata"]["name"], o["metadata"].get("namespace", "")
        papel = o["roleRef"]
        chave = (papel["kind"], espaco if papel["kind"] == "Role" else "", papel["name"])
        if chave not in papeis:
            achados.append(f"traefik: a ligacao `{nome}` da-lhe o papel `{papel['name']}`, que nao esta aqui")
            continue
        recursos = {r for regra in papeis[chave] for r in regra.get("resources") or ["*"]}
        verbos = {v for regra in papeis[chave] for v in regra.get("verbs") or ["*"]}
        if o["kind"] == "ClusterRoleBinding":
            achados += [f"traefik: le `{r}` em todo o cluster" for r in sorted(recursos - _LE_NO_CLUSTER)]
        elif espaco != ESPACO_DA_ENTRADA:
            achados.append(f"traefik: tem um papel em `{espaco}`; so o pode ter em `{ESPACO_DA_ENTRADA}`")
        else:
            ligado = True
        if verbos - {"get", "list", "watch", "update"} or ("update" in verbos and any(
            "update" in r["verbs"] and set(r["resources"]) != {"ingresses/status"} for r in papeis[chave]
        )):
            achados.append(f"traefik: o papel `{papel['name']}` escreve no cluster")
    if not ligado:
        achados.append(f"traefik: sem papel em `{ESPACO_DA_ENTRADA}`")

    for o in objectos:
        if o["metadata"].get("namespace") == ESPACO_DA_ENTRADA and o["kind"] not in _DA_ENTRADA:
            achados.append(f"{ESPACO_DA_ENTRADA}: {o['kind']}/{o['metadata']['name']} nao e da entrada")

    # Pelo nome ou pela imagem, e nao pela conta: com outra conta, tudo o que esta acima olhava para a errada.
    traefiks = [
        o for o in objectos if isinstance(o.get("spec"), dict) and isinstance(o["spec"].get("template"), dict)
        and (o["metadata"]["name"] in _ENTRADAS_DO_TRAEFIK
             or any("traefik" in str(c.get("image")) for c in o["spec"]["template"]["spec"]["containers"]))
    ]
    if (nomes_ := sorted(o["metadata"]["name"] for o in traefiks)) != sorted(_ENTRADAS_DO_TRAEFIK):
        achados.append(f"traefik: esperavam-se {sorted(_ENTRADAS_DO_TRAEFIK)}, e ha {nomes_}")
    for o in traefiks:
        modelo = o["spec"]["template"]["spec"]
        # KAM-653: o da pagina dos gestores so se publica no endereco da rede privada, e os dois nao montam a mesma rota.
        publica = {(p.get("hostIP", ""), p["hostPort"]) for c in modelo["containers"] for p in c.get("ports") or [] if "hostPort" in p}
        classe = [a.partition("=")[2] for c in modelo["containers"] for a in c.get("args") or []
                  if a.startswith("--providers.kubernetesingress.ingressclass")]
        if (publica, classe) != _ENTRADAS_DO_TRAEFIK.get(o["metadata"]["name"]):
            achados.append(f"{o['metadata']['name']}: publica {sorted(publica)} na classe {classe}, e nao so o que lhe cabe")
        if modelo.get("hostNetwork"):
            achados.append(f"{o['metadata']['name']}: na rede do no, onde o endereco da porta nao conta")
        if (o["metadata"].get("namespace"), modelo.get("serviceAccountName")) != _CONTA_DO_TRAEFIK:
            achados.append(f"traefik: corre com a conta `{modelo.get('serviceAccountName')}`, e nao com a que aqui se confere")
        if any("emptyDir" not in v for v in modelo.get("volumes") or []):
            achados.append("traefik: monta mais do que memoria e disco vazio")
        olha = [a.partition("=")[2] for c in modelo["containers"] for a in c.get("args") or []
                if a.startswith("--providers.kubernetesingress.namespaces")]
        if olha != [ESPACO_DA_ENTRADA]:
            achados.append(f"traefik: olha para {olha or 'todos os espacos'}, e nao so para `{ESPACO_DA_ENTRADA}`")
    # O k3s apaga do cluster o que sai de um ficheiro que ja aplicou, mesmo que passe para outro. Visto no ensaio.
    if "kamba-@AMBIENTE@" not in {o["metadata"]["name"] for o in ficheiros.get("entrada.yaml", ()) if o["kind"] == "Namespace"}:
        achados.append("entrada.yaml: o espaco da pilha saiu daqui, e o k3s apagava-o do cluster com tudo o que tem")
    return achados


# ----------------------------------------------------------------- o todo


def espacos(objectos: Objectos, amb: Ambiente) -> list[str]:
    """Cada objecto no espaco do ambiente: um que se enganasse aplicava-se na pilha do outro."""
    sem_espaco = {"Namespace", "ClusterRole", "ClusterRoleBinding"}
    return [
        f"{o['metadata']['name']}: no espaco `{o['metadata'].get('namespace')}`, e nao em `{amb.espaco}`"
        for lista in objectos.values() for o in lista
        if o["kind"] not in sem_espaco and o["metadata"].get("namespace") != amb.espaco
    ]


def varrer_ambiente(raiz: Path, amb: Ambiente) -> list[str]:
    """Os manifestos de um ambiente contra o compose dele."""
    objectos = ler(raiz, amb)
    servicos = fonte.ler(raiz, amb)
    fora, por_ligar = fonte.lista(raiz, amb)
    achados = [f"gerado desactualizado: {f}" for f in gerar.gerar(raiz, escrever=False, amb=amb)]
    achados += listas(objectos, fonte.nomes(raiz, amb), fora, por_ligar)
    achados += espacos(objectos, amb)
    achados += propriedades(objectos, servicos, amb)
    achados += redes(objectos, servicos, gerar.com_saida(raiz, amb), amb)
    if amb.saidas:
        # A allowlist de `prod` e do `compose_prod`, que a confere contra o que cada servico declara.
        achados += saidas(raiz, servicos)
    abertos = {str(d["fqdn"]) for d in load_file(raiz / (gerar.SAIDAS if amb.saidas else SAIDAS_DE_PROD))["destinos"]}
    achados += flags(raiz, servicos, valores.Classificacao(raiz, servicos, valores.Configuracao(raiz, amb=amb)), abertos)
    achados += [f"{n}: sem lista de saidas" for n in sorted(set(servicos) - set(egress_mod.servicos_esperados(raiz)))]
    achados += jobs.varrer(raiz, objectos, servicos, amb=amb)
    inventario = imagens.ler_inventario(raiz)
    for nome, implantacao in implantacoes(objectos).items():
        imagem = implantacao["spec"]["template"]["spec"]["containers"][0].get("image")
        partes = imagens.decompor(imagem) if imagem else None
        if partes and not (partes.digest and inventario.procurar(partes.nome, partes.digest)):
            achados.append(f"{nome}: imagem fora do inventario")
    return achados


def varrer(raiz: Path) -> list[str]:
    achados = varrer_ambiente(raiz, STAGING) + porta_da_internet(instalados(raiz))
    achados += [f"{a.nome}: {x}" for a in AMBIENTES if a is not STAGING for x in varrer_ambiente(raiz, a)]
    prod = (raiz / fonte.PROD).read_text(encoding="utf-8")
    return achados + [f"prod refere staging: {x}" for x in refere(prod, proprios(raiz))]
