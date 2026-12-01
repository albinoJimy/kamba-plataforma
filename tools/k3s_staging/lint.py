"""O que os manifestos **versionados** dizem, conferido contra o compose.

Le os ficheiros, e nao o que o gerador tem na memoria. Cada funcao devolve os
desacordos, por extenso; a lista vazia e o conforme. Os canarios do
`tests/test_lint.py` mexem num objecto de cada vez e exigem o desacordo certo.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePosixPath

from compose_prod import envoy
from kamba_yaml import load_file
from supply_chain import egress as egress_mod
from supply_chain import imagens

from . import fonte, gerar, yaml_estrito

Objectos = dict[str, list[dict]]

#: Os espacos e as etiquetas de fora com que se experimenta cada politica.
TRAEFIK = ("kube-system", {gerar.NOME: "traefik"})
ESTRANHO = ("kube-system", {gerar.NOME: "outro"})
#: As portas com que se experimenta: as das regras, e uma que nenhuma nomeia.
QUALQUER = 4321
PORTAS = (QUALQUER, envoy.PORTA, 8443, 1053, 443, 53, 6443)


class FormaDesconhecida(ValueError):
    """Um manifesto numa forma que este leitor nao sabe avaliar."""


def ler(raiz: Path) -> Objectos:
    """{ficheiro: objectos} dos manifestos versionados."""
    resultado: Objectos = {}
    for ficheiro in sorted((raiz / gerar.MANIFESTOS).iterdir()):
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
    "PersistentVolumeClaim",
})
VOLUMES = frozenset({"configMap", "emptyDir", "persistentVolumeClaim", "projected"})
DO_POD = frozenset({
    "automountServiceAccountToken", "containers", "dnsPolicy", "enableServiceLinks", "securityContext", "volumes",
    "shareProcessNamespace", "serviceAccountName",
})
DO_CONTENTOR = frozenset({
    "name", "image", "imagePullPolicy", "command", "args", "env", "ports", "readinessProbe", "livenessProbe",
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
    achados += [f"{nome}: chave do contentor por conferir: {c}" for c in sorted(set(contentor) - DO_CONTENTOR)]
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
        "sonda": "readinessProbe" in contentor,
        "memoria pedida e o limite": bool(limites.get("memory")) and pedidos.get("memory") == limites["memory"],
        "limite de cpu": bool(limites.get("cpu")),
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


def propriedades(objectos: Objectos, servicos: Mapping[str, fonte.Servico]) -> list[str]:
    achados = [f"tipo por conferir: {o['kind']}" for x in objectos.values() for o in x if o["kind"] not in TIPOS]
    for nome, implantacao in implantacoes(objectos).items():
        achados += _comuns(nome, implantacao)
        if nome in servicos:
            achados += _como_no_compose(implantacao, servicos[nome])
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


def _como_no_compose(implantacao: dict, servico: fonte.Servico) -> list[str]:
    nome = servico.nome
    modelo = implantacao["spec"]["template"]
    especificacao = modelo["spec"]
    contentor = especificacao["containers"][0]
    contexto = contentor.get("securityContext", {})
    limites = contentor.get("resources", {}).get("limits", {})
    ambiente = {e["name"]: e.get("value") for e in contentor.get("env", [])}
    esperado = {
        k: gerar.AMBIENTE[(nome, k)][1] if (nome, k) in gerar.AMBIENTE else v for k, v in servico.literais.items()
    }
    volumes = {v["name"]: v for v in especificacao.get("volumes", [])}
    fontes = [x for f in volumes.get("segredos", {}).get("projected", {}).get("sources", []) for x in f.items()]
    marca = volumes.get(gerar.GATILHO, {}).get("configMap")
    montagens = contentor.get("volumeMounts", [])
    exigido = {
        "o compose endurece-o": servico.so_de_leitura and servico.sem_novos_privilegios and servico.retira == ("ALL",),
        "a imagem": contentor.get("image") == servico.imagem
        and implantacao["metadata"].get("annotations", {}).get(gerar.ORIGEM) == servico.dockerfile,
        "o utilizador": (contexto.get("runAsUser"), contexto.get("runAsGroup")) == (servico.uid, servico.gid),
        "as capacidades dadas": tuple(contexto.get("capabilities", {}).get("add", ())) == servico.acrescenta,
        "a memoria": limites.get("memory") == f"{servico.memoria_mib}Mi",
        "o cpu": limites.get("cpu") == f"{round(float(servico.cpus) * 1000)}m",
        "as replicas": implantacao["spec"].get("replicas") == servico.replicas,
        "o ambiente": ambiente == esperado,
        "a entrada": tuple(contentor.get("command", ())) == servico.entrada,
        "o comando": tuple(contentor.get("args", ()))
        == tuple(gerar.COMANDOS.get((nome, x), x) for x in servico.comando or ()),
        "o segredo por ficheiro": (
            fontes == [("secret", {"name": f"{nome}-segredos"}), ("configMap", {"name": "lancador"})]
            if servico.com_lancador else "segredos" not in volumes
        ),
        "a espera pela base": marca == (
            {"name": gerar.MARCA, "optional": False} if gerar.espera_pela_base(servico) else None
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
            (m["mountPath"], m.get("readOnly", False)) for m in montagens if "configMap" in volumes[m["name"]]
        } == {(d, True) for o, d, _ in servico.volumes if o.startswith(".")},
    }
    return [f"{nome}: nao e como no compose: {o_que}" for o_que, certo in exigido.items() if not certo]


# -------------------------------------------------------------- os caminhos


def _casa(selector: dict, rotulos: Mapping[str, str]) -> bool:
    if set(selector) - {"matchLabels", "matchExpressions"}:
        raise FormaDesconhecida(f"selector: {sorted(selector)}")
    for expressao in selector.get("matchExpressions", []):
        if expressao["operator"] != "NotIn":
            raise FormaDesconhecida(f"operador: {expressao['operator']}")
        if rotulos.get(expressao["key"]) in expressao["values"]:
            return False
    return all(rotulos.get(k) == v for k, v in selector.get("matchLabels", {}).items())


def _porta(regra: dict, porta: int, protocolo: str) -> bool:
    if "ports" not in regra:
        return True
    for p in regra["ports"]:
        if set(p) != {"port", "protocol"}:
            raise FormaDesconhecida(f"porta: {sorted(p)}")
    return any(p["port"] == porta and p["protocol"] == protocolo for p in regra["ports"])


#: Um lado de uma ligacao: (espaco, etiquetas), ou `None` para o mundo la fora.
Lado = tuple[str, Mapping[str, str]] | None
#: Os Pods e os servicos vivem em redes privadas: um bloco que as exceptua e so o mundo.
PRIVADAS = frozenset({"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"})


def _e_o_par(regra: dict, chave: str, outro: Lado) -> bool:
    if set(regra) - {chave, "ports"}:
        raise FormaDesconhecida(f"regra: {sorted(regra)}")
    if chave not in regra:
        return True
    for par in regra[chave]:
        if set(par) - {"podSelector", "namespaceSelector", "ipBlock"}:
            raise FormaDesconhecida(f"par: {sorted(par)}")
        if "ipBlock" in par:
            if outro is None or PRIVADAS - set(par["ipBlock"].get("except", [])):
                return True
            continue
        if outro is None:
            continue
        espaco, rotulos = outro
        if "namespaceSelector" in par:
            no_espaco = _casa(par["namespaceSelector"], {"kubernetes.io/metadata.name": espaco})
        else:
            no_espaco = espaco == gerar.ESPACO
        if no_espaco and _casa(par.get("podSelector", {}), rotulos):
            return True
    return False


def _deixa(politicas: list[dict], sai: bool, eu: Mapping[str, str], outro: Lado, porta: int, protocolo: str) -> bool:
    tipo, regra_de, par = ("Egress", "egress", "to") if sai else ("Ingress", "ingress", "from")
    minhas = [p["spec"] for p in politicas if tipo in p["spec"]["policyTypes"] and _casa(p["spec"]["podSelector"], eu)]
    if not minhas:
        return True
    return any(
        _porta(regra, porta, protocolo) and _e_o_par(regra, par, outro) for m in minhas for regra in m.get(regra_de, [])
    )


Caminho = tuple[str, str, int, str]
#: Um Pod deste espaco que ninguem previu: so ele mostra que o resto esta negado.
IMPREVISTO = "imprevisto"
FORA: dict[str, Lado] = {"mundo": None, "traefik": TRAEFIK, "estranho": ESTRANHO}


def caminhos(objectos: Objectos) -> set[Caminho]:
    """Quem chega a quem, e a que porta, pelo que as politicas versionadas dizem."""
    politicas = list(do_tipo(objectos, "NetworkPolicy"))
    pods = {n: i["spec"]["template"]["metadata"]["labels"] for n, i in implantacoes(objectos).items()}
    pods[IMPREVISTO] = {gerar.NOME: IMPREVISTO}
    resultado: set[Caminho] = set()
    for porta in PORTAS:
        for protocolo in ("TCP", "UDP"):
            for a, ra in pods.items():
                for b, rb in pods.items():
                    if a != b and _deixa(politicas, True, ra, (gerar.ESPACO, rb), porta, protocolo) and _deixa(
                        politicas, False, rb, (gerar.ESPACO, ra), porta, protocolo
                    ):
                        resultado.add((a, b, porta, protocolo))
                for nome, lado in FORA.items():
                    if _deixa(politicas, True, ra, lado, porta, protocolo):
                        resultado.add((a, nome, porta, protocolo))
                    if _deixa(politicas, False, ra, lado, porta, protocolo):
                        resultado.add((nome, a, porta, protocolo))
    return resultado


def caminhos_do_compose(servicos: Mapping[str, fonte.Servico], saem: set[str]) -> set[Caminho]:
    """O que as redes do compose deixam, com as quatro diferencas fechadas.

    1. o `proxy-saida` so recebe de quem tem destinos na lista dele, e so na porta dele;
       no compose, qualquer servico da rede `app` chegava la;
    2. a rede `edge` era a rota para fora, e aqui e so do `proxy-saida`: a borda nao sai,
       e nao fala com ele;
    3. o resolvedor de nomes, que no compose e do Docker;
    4. a entrada da borda vem so do Traefik, em vez de uma porta publicada.
    """
    dentro = {n: set(s.redes) - {"edge"} for n, s in servicos.items() if n != gerar.PROXY}
    resultado: set[Caminho] = {
        (a, b, p, x)
        for a in dentro for b in dentro if a != b and dentro[a] & dentro[b] for p in PORTAS for x in ("TCP", "UDP")
    }
    resultado |= {(n, gerar.PROXY, envoy.PORTA, "TCP") for n in saem & set(servicos)}
    resultado |= {("traefik", gerar.BORDA_SERVICO, 8443, "TCP"), (gerar.PROXY, "mundo", 443, "TCP")}
    for x in ("TCP", "UDP"):
        resultado |= {(n, gerar.DNS, 1053, x) for n in (*dentro, IMPREVISTO)}
        # So o proxy resolve nomes de fora, no resolvedor do no.
        resultado |= {(gerar.PROXY, o, 53, x) for o in FORA}
    # A API do cluster: a politica nao sabe nomear o no, e fecha pela porta.
    resultado |= {(gerar.DNS, o, p, "TCP") for o in FORA for p in (443, 6443)}
    return resultado


def redes(objectos: Objectos, servicos: Mapping[str, fonte.Servico], saem: set[str]) -> list[str]:
    real, esperado = caminhos(objectos), caminhos_do_compose(servicos, saem)

    def dizer(c: Caminho) -> str:
        return f"{c[0]} -> {c[1]}:{c[2]}/{c[3]}"

    return [f"aberto a mais: {dizer(c)}" for c in sorted(real - esperado)] + [
        f"fechado a mais: {dizer(c)}" for c in sorted(esperado - real)
    ]


# --------------------------------------------------------------- as saidas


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
    ]
    achados += [f"{f}: nao e um nome" for f in sorted(abertos) if not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]+", f)]
    return achados


# ----------------------------------------------------- `prod` e os ficheiros


def proprios(raiz: Path) -> set[str]:
    """Os ficheiros que sao so de `staging`, o que o comando das imagens escreve incluido."""
    pastas = ("infra/k3s", "infra/compose/staging", "infra/envs/staging")
    return {
        f.relative_to(raiz).as_posix() for p in pastas for f in (raiz / p).rglob("*") if f.is_file()
    } | {fonte.COMPOSE}


def refere(compose: str, ficheiros: set[str]) -> list[str]:
    """As linhas, fora dos comentarios, em que o compose nomeia um ficheiro, ou uma pasta dele."""
    pastas = {str(p) for f in ficheiros for p in PurePosixPath(f).parents if len(p.parts) >= 2}
    # Estas duas tem tambem o que e de todos os ambientes.
    alvos = {x.lower() for x in ficheiros | pastas} - {"infra/compose", "infra/envs"}
    achados = []
    for linha in compose.splitlines():
        if linha.lstrip().startswith("#"):
            continue
        for palavra in re.findall(r"[\w./-]+", linha.lower()):
            caminho = gerar.relativo(palavra) if not palavra.startswith("/") else palavra
            if caminho in alvos or any(caminho.endswith("/" + a) for a in alvos):
                achados.append(linha.strip())
                break
    return achados


# ----------------------------------------------------------------- o todo


def varrer(raiz: Path) -> list[str]:
    objectos = ler(raiz)
    servicos = fonte.ler(raiz)
    fora, por_ligar = fonte.lista(raiz)
    achados = [f"gerado desactualizado: {f}" for f in gerar.gerar(raiz, escrever=False)]
    achados += listas(objectos, fonte.nomes(raiz), fora, por_ligar)
    achados += propriedades(objectos, servicos)
    achados += redes(objectos, servicos, gerar.com_saida(raiz))
    achados += saidas(raiz, servicos)
    achados += [f"{n}: sem lista de saidas" for n in sorted(set(servicos) - set(egress_mod.servicos_esperados(raiz)))]
    prod = (raiz / fonte.PROD).read_text(encoding="utf-8")
    achados += [f"prod refere staging: {x}" for x in refere(prod, proprios(raiz))]
    inventario = imagens.ler_inventario(raiz)
    for nome, implantacao in implantacoes(objectos).items():
        imagem = implantacao["spec"]["template"]["spec"]["containers"][0].get("image")
        partes = imagens.decompor(imagem) if imagem else None
        if partes and not (partes.digest and inventario.procurar(partes.nome, partes.digest)):
            achados.append(f"{nome}: imagem fora do inventario")
    return achados
