"""Os manifestos versionados de cada ambiente, gerados do compose dele (KAM-272, KAM-428).

    python -m k3s_staging --root .. gerar              escreve
    python -m k3s_staging --root .. gerar --verificar  compara, e falha se divergir

Tres coisas **nao** estao no ficheiro versionado, e poe-as o `aplicar`:

* a `image:` das imagens nossas, porque o endereco do registo nao se versiona e o
  `supply_chain` recusa uma imagem sem *digest*. Fica a anotacao com o Dockerfile;
* o endereco do resolvedor de nomes do espaco, que so existe depois de criado;
* o conteudo dos `ConfigMap` (os ficheiros do repositorio) e dos `Secret` (os
  valores do cofre). Nenhum valor passa por um ficheiro versionado.
"""

from __future__ import annotations

import tempfile
from pathlib import Path, PurePosixPath

from compose_prod import envoy
from compose_prod import lint as compose_lint
from compose_prod import segredos
from kamba_yaml import load_file

from . import fonte, valores, yaml_estrito
from .ambiente import STAGING, Ambiente

#: Os de `staging`, para quem so fala com esse cluster (o `aplicar`, a jornada, a loja). O que se gera
#: para um ambiente le-se do `Ambiente` que se passa.
MANIFESTOS = STAGING.manifestos
SAIDAS = STAGING.saidas
ENVOY = STAGING.envoy
BORDA = STAGING.borda
LANCADOR = "infra/compose/lancador/lancador.sh"
ESPACO = STAGING.espaco

#: As etiquetas e as anotacoes dos objectos.
NOME = "app.kubernetes.io/name"
REDE = "kamba/rede-"
SAIDA = "kamba/saida"
ORIGEM = "kamba/imagem"
GATILHO = "base"
#: Onde a marca se monta. **Tem de ser montada**: o kubelet nao espera por um volume que
#: nenhum contentor usa.
GATILHO_EM = "/run/base-preparada"
#: O prazo de uma implantacao que nao progride. Maior do que a espera do `aplicar` (900 s): a
#: omissao sao 600 s, que e o `start_period` do Chatwoot e do LiteLLM, sem o puxar da imagem.
PRAZO = 1200

#: A pagina dos gestores (KAM-653). O que a liga vive no servidor e nao aqui, em dois ConfigMap opcionais que o
#: `pagina-dos-gestores.sh` escreve: o endereco, e a lista das chaves de quem entra. Sem eles arranca desligada.
GESTAO = "gestao"
#: KAM-654: a pagina e quem lhe confere as assinaturas. Os dois leem a mesma lista e ligam-se juntos.
DA_GESTAO = (GESTAO, "gestao-porteiro")
PESSOAS_DA_GESTAO = "gestao-pessoas"
PASTA_DA_GESTAO = "/run/kamba-gestao"
PORTA_DA_GESTAO = 3019
TRAEFIK_DA_GESTAO = "traefik-gestao"

PROXY = "proxy-saida"
BORDA_SERVICO = "proxy-tls"
PORTA_DA_ENTRADA = 8443
DNS = "dns"
#: Os que guardam estado: sobem antes do passo da base, e nao esperam por ele.
ESTADO = ("postgres", "queue", "seaweedfs")
#: O `ConfigMap` que so existe quando o passo da base acabou bem.
MARCA = "base-preparada"

#: As redes que nao sao a Internet: o proxy de saida nao volta por elas para dentro.
PRIVADAS = ("10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16")

#: A do contentor do Traefik (`infra/k3s/instalacao/manifestos/entrada.yaml`), e nao a publica do no.
PORTA_DO_TRAEFIK = 8443

#: O tamanho de cada volume. *Proposta*, sem medicao.
VOLUMES = {
    "postgres-data": "20Gi", "postgres-log": "2Gi", "queue-data": "2Gi",
    "seaweedfs-data": "20Gi", "antivirus-data": "1Gi",
    "prometheus-data": "10Gi", "alertmanager-data": "1Gi",
    "alertas-sms-data": "1Gi",
    # KAM-575: a fila tem 8 GiB de limite; a base reposta pede o tamanho da base e um terco.
    "postgres-arquivo": "10Gi", "postgres-descartavel": "30Gi",
}

DNS_IMAGEM = (
    "rancher/mirrored-coredns-coredns:1.14.7"
    "@sha256:7efd3c635b03efd68c4e8398fc45f0d993d0e9ab016f72c1cefb0fd6d01aa286"
)
_COREFILE = """\
cluster.local:1053 {
    errors
    health :8080
    ready :8181
    kubernetes cluster.local {
        namespaces @ESPACO@
    }
}
.:1053 {
    errors
    template ANY ANY {
        rcode NXDOMAIN
    }
}
"""


def corefile(amb: Ambiente = STAGING) -> str:
    """O resolvedor so le os nomes do espaco do ambiente."""
    return _COREFILE.replace("@ESPACO@", amb.espaco)


#: O de `staging`, que o `aplicar` leva ao cluster.
COREFILE = corefile()

_CABECALHO = """\
GERADO por `python -m k3s_staging gerar` do {compose}
(KAM-272). Nao editar a mao: o ensaio do `tools/k3s_staging` compara-o com o gerado."""

_CABECALHO_DO_ENVOY = """\
# Proxy de saida do ambiente de validacao — KAM-272, linha (e) do ADR-L013.
#
# FICHEIRO GERADO de `infra/k3s/staging/saidas.yaml` por `python -m k3s_staging gerar`.
# O de `prod` e o `infra/compose/envoy/envoy.yaml`, que nao muda por causa deste.
"""


def endurecimento(uid: int, gid: int, acrescenta: tuple[str, ...] = ()) -> dict:
    """O `securityContext` de qualquer contentor deste espaco."""
    return {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]} | ({"add": list(acrescenta)} if acrescenta else {}),
        "readOnlyRootFilesystem": True,
        "runAsGroup": gid,
        "runAsNonRoot": True,
        "runAsUser": uid,
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def do_pod(gid: int) -> dict:
    return {"fsGroup": gid, "runAsNonRoot": True, "seccompProfile": {"type": "RuntimeDefault"}}


def pedido_de_memoria(memoria_mib: int) -> int:
    """Metade do limite, arredondada para cima.

    Decisao reversivel da coordenacao (2026-12-02): o primeiro no tem 23 GiB, e a pilha pede
    22,6 GiB de limites; com o pedido igual ao limite, o escalonador deixava Pods por
    arrancar. O limite fica o do compose, e e ele que corta. Com os tres nos do ADR-L013
    volta-se a pedir o limite.
    """
    return -(-memoria_mib // 2)


#: KAM-531: o pedido e tambem o peso, quando o no esta cheio. Com um decimo, o antivirus levou 79 s de `staging` a carregar as
#: assinaturas; ensaiado com 12 vizinhos ocupados, 52 s com 100m e 14 s com 500m (*proposta*). O tecto nao muda.
#: KAM-567: o `litellm` gasta cerca de 32 s de CPU a arrancar. Com o no cheio: 302 s com 150m, 61 s com 500m e 32 s com
#: 1000m (*proposta*), e a instalacao espera 360 s (`ESPERAS`): em `staging` ja levou 270.
PEDIDO_DE_CPU = {"antivirus": 500, "litellm": 1000}


def recursos(memoria_mib: int, cpus: str, nome: str = "") -> dict:
    # O do CPU e um decimo (*proposta*): o `cpus` do compose e um tecto e nao uma reserva.
    mili = round(float(cpus) * 1000)
    return {
        "limits": {"cpu": f"{mili}m", "memory": f"{memoria_mib}Mi"},
        "requests": {"cpu": f"{PEDIDO_DE_CPU.get(nome) or max(mili // 10, 10)}m", "memory": f"{pedido_de_memoria(memoria_mib)}Mi"},
    }


def etiquetas(nome: str, redes: tuple[str, ...], sai: bool) -> dict[str, str]:
    """`edge` nao tem etiqueta: era a rede da rota para fora, que aqui e politica propria."""
    dentro = () if nome == PROXY else redes
    return (
        {NOME: nome}
        | {f"{REDE}{r}": "sim" for r in dentro if r != "edge"}
        | ({SAIDA: "sim"} if sai else {})
    )


def ficheiros_de(
    raiz: Path, servico: fonte.Servico, amb: Ambiente = STAGING
) -> list[tuple[str, dict[str, str], str, bool]]:
    """(caminho no contentor, {chave do ConfigMap: ficheiro do repositorio}, nome do volume, e pasta)."""
    resultado = []
    for indice, (origem, destino, _) in enumerate(servico.volumes):
        if not origem.startswith("."):
            continue
        caminho = amb.trocados.get(origem) or relativo(origem)
        alvo = raiz / caminho
        if alvo.is_dir():
            chaves = {
                f"{indice}-{f.name}": f"{caminho}/{f.name}" for f in sorted(alvo.iterdir()) if f.is_file()
            }
            resultado.append((destino, chaves, f"ficheiros-{indice}", True))
        else:
            resultado.append((destino, {f"{indice}-{alvo.name}": caminho}, f"ficheiros-{indice}", False))
    return resultado


def relativo(origem: str) -> str:
    partes: list[str] = []
    for parte in (*PurePosixPath(fonte.BASE_DO_COMPOSE).parts, *PurePosixPath(origem).parts):
        if parte == "..":
            partes.pop()
        elif parte != ".":
            partes.append(parte)
    return "/".join(partes)


def montagem_dos_segredos(molde: str, chaves: list[str], amb: Ambiente = STAGING) -> tuple[dict, dict]:
    """(volume, montagem): o molde, as chaves do Secret que ele le, e o lancador de `prod`.

    No sitio de `prod`: o lancador carrega `/run/kamba/segredos.env`, que aqui e o molde (sem
    valores, num ConfigMap); os valores estao ao lado, em `/run/kamba/valores/`, so os que o
    molde le (KAM-294).
    """
    pasta = str(PurePosixPath(segredos.FICHEIRO_NO_CONTENTOR).parent)
    fontes: list[dict] = [{"configMap": {"name": molde}}]
    prefixo = PurePosixPath(valores.PASTA).relative_to(pasta)
    das_trocas = [c for c in chaves if amb.vem_das_trocas(c)]
    se_houver = [c for c in chaves if c in valores.OPCIONAIS]
    if se_houver:
        fontes.append({"secret": {
            "items": [{"key": c, "path": f"{prefixo}/{c}"} for c in se_houver], "name": amb.segredo, "optional": True,
        }})
    if do_segredo := [c for c in chaves if c not in das_trocas and c not in se_houver]:
        fontes.append({"secret": {
            "items": [{"key": c, "path": f"{prefixo}/{c}"} for c in do_segredo], "name": amb.segredo,
        }})
    if das_trocas:
        # Opcional: fora de uma troca nao ha chave anterior, e o Pod tem de arrancar na mesma (KAM-577).
        fontes.append({"secret": {
            "items": [{"key": c, "path": f"{prefixo}/{c}"} for c in das_trocas], "name": amb.segredo_das_trocas,
            "optional": True,
        }})
    fontes.append({"configMap": {"name": "lancador"}})
    volume = {"name": "segredos", "projected": {"defaultMode": 0o440, "sources": fontes}}
    return volume, {"mountPath": pasta, "name": "segredos", "readOnly": True}


def montagem_do_segredo_proprio(nome: str) -> tuple[dict, dict]:
    """(volume, montagem): um Secret `<nome>-segredos` com o ficheiro inteiro, e o lancador.

    A forma de antes do KAM-294, para quem traz os proprios valores num ficheiro de ambiente:
    o `db/loja_staging.py` do KAM-276. Os servicos e os passos do `aplicar` nao a usam.
    """
    pasta = str(PurePosixPath(segredos.FICHEIRO_NO_CONTENTOR).parent)
    fontes = [{"secret": {"name": f"{nome}-segredos"}}, {"configMap": {"name": "lancador"}}]
    volume = {"name": "segredos", "projected": {"defaultMode": 0o440, "sources": fontes}}
    return volume, {"mountPath": pasta, "name": "segredos", "readOnly": True}


def configmap_do_molde(nome: str, texto: str, amb: Ambiente = STAGING) -> dict:
    return {
        "apiVersion": "v1", "kind": "ConfigMap",
        "metadata": {"name": f"{nome}-segredos", "namespace": amb.espaco, "labels": {NOME: nome}},
        "data": {PurePosixPath(segredos.FICHEIRO_NO_CONTENTOR).name: texto},
    }


def memoria(nome: str, caminho: str, tamanho: str | None) -> tuple[dict, dict]:
    volume = {"emptyDir": {"medium": "Memory"} | ({"sizeLimit": tamanho} if tamanho else {}), "name": nome}
    return volume, {"mountPath": caminho, "name": nome}


#: KAM-421 (decisao do fundador de 2026-12-22): a sonda de 30 em 30 s, com 10 s de prazo, em
#: vez dos tempos do compose. Medido no no: 36 sondas `exec` de 10 em 10 s eram o grosso dos
#: ~2 a 3 nucleos do `k3s.service`, e o prazo de 5 s caia com o CPU estrangulado.
PERIODO_DA_SONDA = 30
PRAZO_DA_SONDA = 10


#: KAM-469: enquanto o contentor nao responde a primeira vez, pergunta-se de 3 em 3 s, so nos servicos com `httpGet`.
#: Sem isto, a primeira pergunta falha com o processo por abrir a porta, e a seguinte vem 30 s depois. Quando responde,
#: o `kubelet` corre logo a `readinessProbe`, e dai em diante valem os 30 s do KAM-421. Os `exec` ficam de fora: foram
#: eles que pesaram no no.
PERIODO_DO_ARRANQUE = 3
#: Uma `startupProbe` que esgota as tentativas **reinicia** o contentor, e a `readinessProbe` nunca o faz. Por isso o
#: prazo e folgado: 900 s, contra os 120 s por replica que a instalacao do `release` espera antes de reverter
#: (`release/staging.py`). Um arranque que coubesse nela nunca e reiniciado. *Proposta*; falta o arranque mais lento medido.
TENTATIVAS_DO_ARRANQUE = 300


#: KAM-490: quanto a entrada antiga continua a atender depois da ordem de parar, antes de o Caddy a receber. O Traefik
#: junta as mudancas em voltas de 2 s, e ate la ainda lhe manda pedidos: sem a espera, davam 502 (medido,
#: `docs/evidencia/KAM-490.md`). Os 30 s do Pod contam a partir daqui: ficam 20 para acabar os pedidos a meio.
#: *Proposta*, igual aos 10 s do `com`.
ESPERA_A_SAIDA_S = 10
LITELLM = "litellm"
#: KAM-567: o proxy escreve o gasto na base de 10 a 15 s, e ao parar pode perder o das ultimas chamadas. Com 20 s sem pedidos
#: novos antes de parar, bateu sempre certo; sem eles faltou em duas trocas de cinco (`docs/evidencia/KAM-567.md` §5.1).
#: *Proposta*.
ESPERA_DO_PROXY_S = 20


def saida_de(nome: str) -> dict | None:
    """O que o Pod faz entre a ordem de parar e o `SIGTERM`. So os que nao sao nossos: o `com` espera no proprio codigo."""
    segundos = {BORDA_SERVICO: ESPERA_A_SAIDA_S, LITELLM: ESPERA_DO_PROXY_S}.get(nome)
    return {"preStop": {"sleep": {"seconds": segundos}}} if segundos else None


def arranque_da_entrada(amb: Ambiente = STAGING) -> list[str]:
    """KAM-490: o Caddy de pe e a escutar na porta da entrada, **e** a rede do Pod novo a funcionar.

    A sonda de prontidao so pergunta ao proprio Caddy, que responde antes de as regras de rede chegarem ao Pod: ficava
    pronto sem conseguir falar com ninguem. O nome e o do proprio servico, que existe sempre: um servico de tras em
    baixo nao impede a entrada de abrir.
    """
    nome = f"{BORDA_SERVICO}.{amb.espaco}.svc.cluster.local"
    return [
        "/bin/sh", "-c",
        f"wget -q -O /dev/null http://127.0.0.1:2019/config/ && nc -z 127.0.0.1 {PORTA_DA_ENTRADA} && nslookup {nome} >/dev/null",
    ]


#: KAM-531: a 2026-12-28 o antivirus nao ficou pronto nos 120 s da primeira instalacao. Leva 15 s a carregar as
#: assinaturas, e a pergunta seguinte da prontidao so vinha aos 30 ou aos 60.
ANTIVIRUS = "antivirus"


def _sonda_de_arranque(servico: fonte.Servico, amb: Ambiente = STAGING) -> dict | None:
    if servico.nome == ANTIVIRUS:
        # Um `exec`, mas so ate a primeira resposta, como o da entrada.
        return {
            "exec": {"command": list(servico.sonda)}, "failureThreshold": TENTATIVAS_DO_ARRANQUE,
            "periodSeconds": PERIODO_DO_ARRANQUE, "timeoutSeconds": PRAZO_DA_SONDA,
        }
    if servico.nome == BORDA_SERVICO:
        # Um `exec`, mas so ate a primeira resposta: nao e a sonda repetida que pesou no no (KAM-421).
        return {
            "exec": {"command": arranque_da_entrada(amb)}, "failureThreshold": TENTATIVAS_DO_ARRANQUE,
            "periodSeconds": PERIODO_DO_ARRANQUE, "timeoutSeconds": PRAZO_DA_SONDA,
        }
    http = servico.sonda_http
    return http and {
        "failureThreshold": TENTATIVAS_DO_ARRANQUE,
        "httpGet": {"path": http[0], "port": http[1]},
        "periodSeconds": PERIODO_DO_ARRANQUE,
        "timeoutSeconds": PRAZO_DA_SONDA,
    }


def _sonda(servico: fonte.Servico) -> dict:
    http = servico.sonda_http
    if http:
        forma: dict = {"httpGet": {"path": http[0], "port": http[1]}}
    else:
        comando = ["/bin/sh", "-c", *servico.sonda] if servico.sonda_em_shell else list(servico.sonda)
        if servico.com_lancador and servico.sonda_em_shell:
            # O `exec` da sonda nao herda o ambiente do PID 1: o lancador da-lho, como em `prod`.
            comando = [*fonte.LANCADOR, *comando]
        forma = {"exec": {"command": comando}}
    return forma | {
        "failureThreshold": servico.sonda_tempos["retries"],
        "periodSeconds": PERIODO_DA_SONDA,
        "timeoutSeconds": PRAZO_DA_SONDA,
    }


#: O que o contentor de entrada de um passo, de um *job* ou de um servico que abre a base corre:
#: espera que a base responda.
#:
#: Medido no no (KAM-294): as regras de rede do k3s chegam a um Pod novo uns segundos depois de
#: ele arrancar, e um passo que liga a base logo no inicio perdia essa corrida (`Can't create a
#: connection to host postgres`). O contentor principal herda o endereco deste, e com ele as regras.
#: Medido outra vez no KAM-309, num `CronJob`: o `REJECT` do kube-router a frente do `dns` no
#: segundo em que o Pod nasce, e o `prazo-do-dono` a sair com 1 em parte das voltas. A espera
#: resolve o nome e liga a porta, e por isso cobre as duas regras: a do resolvedor e a da base.
#: KAM-321: num servico tambem. O `worker-canal-entrada` reiniciou uma vez no `aplicar` da `5b069737`,
#: com `excepcao_nao_tratada:Error` antes do `midia_ligada`, quando o primeiro `connect` a base nao
#: tem nova tentativa; o nascimento do Pod e o mesmo, e a espera tambem.
#:
#: KAM-459: corre na imagem do `postgres`, que e fixa e ja esta no no. Com a do `db/Dockerfile`, que muda
#: em cada release, o modelo do Pod mudava sempre, e o Chatwoot e o LiteLLM paravam sem terem mudado.
#: O tecto e o pior caso da espera anterior: 120 voltas de ate 3 s.
ESPERA_PELA_BASE = "until pg_isready -q -h postgres -p 5432 -t 2; do sleep 1; done"
TECTO_DA_ESPERA_S = 360
#: O nome do contentor de espera, nos passos, nos *jobs* e nos servicos que abrem a base.
ESPERA = "espera-pela-base"


def contentor_de_espera(imagem: str | None = None) -> dict:
    """O contentor de entrada que espera pela base. Sem imagem, o `aplicar` da-lhe a do `postgres`."""
    uid = segredos.UID_POR_NOME["nobody"]
    contentor: dict = {"name": ESPERA}
    if imagem:
        contentor["image"] = imagem
    return contentor | {
        "imagePullPolicy": "IfNotPresent", "command": ["timeout", str(TECTO_DA_ESPERA_S), "/bin/sh", "-c", ESPERA_PELA_BASE],
        "resources": recursos(64, "0.25"), "securityContext": endurecimento(uid, uid),
    }


#: As redes onde esta a base. A `atendimento-dados` e a do Chatwoot (KAM-333), que saiu da `data`.
REDES_DA_BASE = ("data", "atendimento-dados")


def espera_pela_base(servico: fonte.Servico) -> bool:
    return any(r in servico.redes for r in REDES_DA_BASE) and servico.nome not in ESTADO


#: Os que um contentor corre pelo nome: um ConfigMap nao guarda o modo de um ficheiro (KAM-575).
#: Pela lista e nao pelo modo no disco, que a imagem de *release* pode nao trazer.
CORRIDOS_PELO_NOME = frozenset({"infra/backup/entregar-ao-pgbackrest.sh"})


def pod(
    raiz: Path, servico: fonte.Servico, sai: bool, chaves: list[str] | None = None, amb: Ambiente = STAGING,
) -> dict:
    volumes: list[dict] = []
    montagens: list[dict] = []

    def montar(par: tuple[dict, dict]) -> None:
        volumes.append(par[0])
        montagens.append(par[1])

    for indice, (caminho, tamanho) in enumerate(servico.tmpfs):
        montar(memoria(f"memoria-{indice}", caminho, tamanho))
    for origem, destino, so_leitura in servico.volumes:
        if not origem.startswith("."):
            montar((
                {"name": origem, "persistentVolumeClaim": {"claimName": origem}
                 | ({"readOnly": True} if so_leitura else {})},
                {"mountPath": destino, "name": origem} | ({"readOnly": True} if so_leitura else {}),
            ))
    for destino, do_mapa, nome, pasta in ficheiros_de(raiz, servico, amb):
        itens = [{"key": k, "path": k.partition("-")[2]} for k in do_mapa]
        mapa: dict = {"items": itens, "name": f"{servico.nome}-ficheiros"}
        if CORRIDOS_PELO_NOME & {(raiz / f).resolve().relative_to(raiz.resolve()).as_posix() for f in do_mapa.values()}:
            mapa["defaultMode"] = 0o555
        volumes.append({"configMap": mapa, "name": nome})
        montagens.append(
            {"mountPath": destino, "name": nome, "readOnly": True} | ({} if pasta else {"subPath": itens[0]["path"]})
        )
    if servico.com_lancador:
        montar(montagem_dos_segredos(f"{servico.nome}-segredos", chaves or [], amb))
    if servico.nome in DA_GESTAO:
        montar((
            {"configMap": {"name": PESSOAS_DA_GESTAO, "optional": True}, "name": "pessoas"},
            {"mountPath": PASTA_DA_GESTAO, "name": "pessoas", "readOnly": True},
        ))
    if espera_pela_base(servico):
        montar((
            {"configMap": {"name": MARCA, "optional": False}, "name": GATILHO},
            {"mountPath": GATILHO_EM, "name": GATILHO, "readOnly": True},
        ))

    comando = [amb.comandos.get((servico.nome, x), x) for x in servico.comando or ()]
    ambiente = [
        {"name": k, "value": amb.literais[(servico.nome, k)][1] if (servico.nome, k) in amb.literais else v}
        for k, v in sorted(servico.literais.items())
    ]
    contentor = {"name": servico.nome}
    if servico.imagem:
        contentor["image"] = servico.imagem
    contentor |= {"imagePullPolicy": "IfNotPresent"}
    if servico.entrada:
        contentor["command"] = list(servico.entrada)
    if comando:
        contentor["args"] = comando
    if ambiente:
        contentor["env"] = ambiente
    if servico.nome in DA_GESTAO:
        contentor["envFrom"] = [{"configMapRef": {"name": GESTAO, "optional": True}}]
    if servico.porta_publica:
        contentor["ports"] = [{"containerPort": servico.porta_publica, "name": "entrada"}]
    contentor |= {
        "readinessProbe": _sonda(servico),
        "resources": recursos(servico.memoria_mib, servico.cpus, servico.nome),
        "securityContext": endurecimento(servico.uid, servico.gid, servico.acrescenta),
        "volumeMounts": montagens,
    }
    arranque = _sonda_de_arranque(servico, amb)
    if arranque:
        contentor["startupProbe"] = arranque
    if saida_de(servico.nome):
        contentor["lifecycle"] = saida_de(servico.nome)
    if servico.volumes == () and not montagens:
        raise fonte.FormaDesconhecida(f"`{servico.nome}`: sem nenhuma montagem")
    especificacao: dict = {
        "automountServiceAccountToken": False,
        "containers": [contentor],
        # So o proxy de saida resolve nomes de fora; os outros levam o resolvedor do espaco.
        "dnsPolicy": "Default" if servico.nome == PROXY else "None",
        "enableServiceLinks": False,
        "securityContext": do_pod(servico.gid) | ({"supplementalGroups": list(servico.grupos)} if servico.grupos else {}),
        "volumes": volumes,
    }
    if servico.prazo_de_saida is not None:
        especificacao["terminationGracePeriodSeconds"] = servico.prazo_de_saida
    if espera_pela_base(servico):
        # KAM-321: a marca diz que a base esta preparada; a espera, que a rede do Pod ja chega a ela.
        especificacao["initContainers"] = [contentor_de_espera()]
    if servico.nome in fonte.COM_INIT:
        # O `init: true` de `prod`: o servidor nao e o PID 1, e alguem recolhe os orfaos.
        especificacao["shareProcessNamespace"] = True
    return {"metadata": {"labels": etiquetas(servico.nome, servico.redes, sai)}, "spec": especificacao}


#: Os servicos de uma replica que aguentam duas durante a troca (KAM-459): o novo fica pronto antes de o
#: antigo parar. O `com` so serve pedidos: nao consome filas nem tem tarefas periodicas, cada escrita e uma
#: transaccao na base, e a importacao em fundo tranca a linha e confirma a marca. A prova dos que ficam de
#: fora esta no `docs/evidencia/KAM-459.md`. O `proxy-tls` (KAM-490) so encaminha pedidos: nao consome filas, nao
#: guarda nada em disco nem ocupa uma porta do no; a prova esta no `docs/evidencia/KAM-490.md`. O `gwy-canais` (KAM-515)
#: so serve pedidos, e a rota dele correu ate aqui nas duas replicas do `gwy`: a prova esta no ticket. O `onboarding-web`
#: (KAM-521) so serve pedidos, porque as tarefas sao do `onboarding-lote` e do `onboarding-provisionamento`: o
#: `services/onboarding-web/tests/so_pedidos.test.ts` recusa uma nova, e a prova esta no `docs/evidencia/KAM-521.md`. O
#: `litellm` (KAM-567) soma o gasto a base por incremento, e ao parar escreve o que lhe falta; dois ao mesmo tempo, tambem de
#: versoes diferentes, mediram-se no `docs/evidencia/KAM-567.md` §5.1. **Uma imagem nova dele repete essa medicao.** Um
#: nome novo aqui pede a mesma prova, e a de que acaba os pedidos a meio ao parar.
SOBREPOEM = frozenset({"com", "gwy-canais", "onboarding-web", BORDA_SERVICO, LITELLM})

#: KAM-567: quantas esperas da instalacao tem um servico de uma replica que arranca devagar. So serve a quem esta no
#: `SOBREPOEM`: o antigo continua a servir, e esperar mais nao corta nada. Com 3, 360 s:
#: decisao do fundador de 2026-12-31, «Sim, ate 6 minutos»; o `litellm` ja levou 270.
ESPERAS = {LITELLM: 3}


def troca(servico: fonte.Servico) -> dict:
    """A estrategia de troca dos Pods de um servico."""
    if servico.nome in SOBREPOEM:
        # Escrito por extenso: assim o campo e do nosso gestor, e voltar ao `Recreate` tira-o. Com os
        # valores por omissao da API, ela recusa um `rollingUpdate` que sobrou (KAM-310).
        return {"rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}, "type": "RollingUpdate"}
    # Uma replica e uma: duas ao mesmo tempo na troca partiam a ordem das filas.
    return {"type": "Recreate" if servico.replicas == 1 else "RollingUpdate"}


def implantacao(
    raiz: Path, servico: fonte.Servico, sai: bool, chaves: list[str] | None = None, amb: Ambiente = STAGING,
) -> dict:
    meta: dict = {"name": servico.nome, "namespace": amb.espaco, "labels": {NOME: servico.nome}}
    if servico.dockerfile:
        meta["annotations"] = {ORIGEM: servico.dockerfile}
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": meta,
        "spec": {
            "progressDeadlineSeconds": PRAZO,
            "replicas": servico.replicas,
            "revisionHistoryLimit": 3,
            "selector": {"matchLabels": {NOME: servico.nome}},
            "strategy": troca(servico),
            "template": pod(raiz, servico, sai, chaves, amb),
        },
    }


def _servico_de_nomes(nome: str, porta: int | None, amb: Ambiente = STAGING) -> dict:
    corpo: dict = {"selector": {NOME: nome}}
    if porta is None:
        # Sem endereco proprio: o nome da um endereco por replica, como no DNS do
        # Docker, e e disso que o Prometheus e a borda vivem.
        corpo = {"clusterIP": "None"} | corpo
    else:
        corpo["ports"] = [{"name": "entrada", "port": porta, "protocol": "TCP", "targetPort": porta}]
    return {
        "apiVersion": "v1", "kind": "Service",
        "metadata": {"name": nome, "namespace": amb.espaco, "labels": {NOME: nome}}, "spec": corpo,
    }


def _volume(nome: str, amb: Ambiente = STAGING) -> dict:
    return {
        "apiVersion": "v1", "kind": "PersistentVolumeClaim",
        "metadata": {"name": nome, "namespace": amb.espaco},
        "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": VOLUMES[nome]}}},
    }


def _lista(objectos: list[dict]) -> dict:
    return {"apiVersion": "v1", "kind": "List", "items": objectos}


def espaco(amb: Ambiente = STAGING) -> dict:
    return {
        "apiVersion": "v1", "kind": "Namespace",
        "metadata": {
            "name": amb.espaco,
            "labels": {f"pod-security.kubernetes.io/{m}": "restricted" for m in ("audit", "enforce", "warn")},
        },
    }


def _politica(nome: str, quem: dict, **regras: list) -> dict:
    tipos = [t for t, chave in (("Ingress", "ingress"), ("Egress", "egress")) if chave in regras]
    return {
        "apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy",
        "metadata": {"name": nome, "namespace": ESPACO},
        # Uma lista vazia nao se escreve: o servidor nao a guarda, e cada aplicacao seguinte via
        # uma diferenca e subia a geracao (medido no ensaio).
        "spec": {"podSelector": quem, "policyTypes": tipos} | {k: v for k, v in regras.items() if v},
    }


def _com(**pares: str) -> dict:
    return {"matchLabels": dict(pares)}


def _tcp(*portas: int) -> list[dict]:
    return [{"port": p, "protocol": "TCP"} for p in portas]


def politicas(redes: list[str], amb: Ambiente = STAGING, gestao: bool = False) -> list[dict]:
    """Tudo negado; cada rede do compose reaberta; o proxy, a borda e o DNS, um a um."""
    objectos = [_politica("negar-tudo", {}, ingress=[], egress=[])]
    for rede in redes:
        membros = {"matchLabels": {f"{REDE}{rede}": "sim"}}
        objectos.append(_politica(
            f"rede-{rede}", membros,
            ingress=[{"from": [{"podSelector": membros}]}], egress=[{"to": [{"podSelector": membros}]}],
        ))
    so_o_proxy = {"matchLabels": {NOME: PROXY}}
    quem_sai = {"matchLabels": {SAIDA: "sim"}}
    so_a_borda = {"matchLabels": {NOME: BORDA_SERVICO}}
    so_o_dns = {"matchLabels": {NOME: DNS}}
    resolver = [{"port": 1053, "protocol": p} for p in ("UDP", "TCP")]
    objectos += [
        _politica("saida-ao-proxy", quem_sai,
                  egress=[{"ports": _tcp(envoy.PORTA), "to": [{"podSelector": so_o_proxy}]}]),
        _politica("proxy-recebe", so_o_proxy,
                  ingress=[{"from": [{"podSelector": quem_sai}], "ports": _tcp(envoy.PORTA)}]),
        _politica("proxy-sai", so_o_proxy, egress=[
            # Para fora, e nunca para uma rede privada: quem chega ao proxy nao volta para dentro.
            # A 465 e a do correio (KAM-580), so em `staging`; o nome e a porta certos impoe-nos o Envoy.
            {"ports": _tcp(443) + (_tcp(465) if amb.saidas else []), "to": [{"ipBlock": {
                "cidr": "0.0.0.0/0", "except": list(PRIVADAS),
            }}]},
            # KAM-522: a sonda da entrada. O nome publico leva ao proprio no, que troca o destino
            # pelo Pod do Traefik antes de as politicas o verem: sem isto era uma rede privada.
            {"ports": _tcp(PORTA_DO_TRAEFIK), "to": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {NOME: "traefik"}},
            }]},
            # O resolvedor do no pode estar em qualquer sitio: a 53 fica sem destino nomeado.
            {"ports": [{"port": 53, "protocol": p} for p in ("UDP", "TCP")]},
        ]),
        # A entrada do cluster e do KAM-271: o Traefik termina o TLS e fala em claro com a borda.
        _politica("entrada", so_a_borda, ingress=[{
            "from": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {NOME: "traefik"}},
            }],
            "ports": _tcp(PORTA_DA_ENTRADA),
        }]),
        # A pagina dos gestores (KAM-653): so o Traefik dela, que escuta na rede privada das pessoas. O publico nao.
        *([_politica("entrada-da-gestao", {"matchLabels": {NOME: GESTAO}}, ingress=[{
            "from": [{
                "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                "podSelector": {"matchLabels": {NOME: TRAEFIK_DA_GESTAO}},
            }],
            "ports": _tcp(PORTA_DA_GESTAO),
        }])] if gestao else []),
        _politica("nomes", {"matchExpressions": [{"key": NOME, "operator": "NotIn", "values": [DNS, PROXY]}]},
                  egress=[{"ports": resolver, "to": [{"podSelector": so_o_dns}]}]),
        # A saida dele, para a API do cluster e mais nada, poe-a o `aplicar`: os enderecos
        # nao se versionam (`api_do_cluster`).
        _politica("resolvedor", so_o_dns, ingress=[{"from": [{"podSelector": {}}], "ports": resolver}]),
    ]
    for objecto in objectos:
        objecto["metadata"]["namespace"] = amb.espaco
    return objectos


def api_do_cluster(enderecos: list[str], porta: int, amb: Ambiente = STAGING) -> dict:
    """A unica saida do resolvedor. A porta e a de depois da traducao do endereco do servico."""
    politica = _politica("resolvedor-api", {"matchLabels": {NOME: DNS}}, egress=[
        {"ports": _tcp(porta), "to": [{"ipBlock": {"cidr": f"{e}/32"}} for e in enderecos]}
    ])
    politica["metadata"]["namespace"] = amb.espaco
    return politica


def resolvedor(amb: Ambiente = STAGING) -> list[dict]:
    """O resolvedor do espaco: so os nomes do cluster, e nenhum de fora.

    O do `kube-system` reencaminha para fora, e um Pod com a porta 53 aberta para ele
    tirava dados por uma consulta. As redes `internal` do Docker nao deixam.
    """
    nome = f"{amb.espaco}-{DNS}"
    meta = {"name": DNS, "namespace": amb.espaco, "labels": {NOME: DNS}}
    conta = {"kind": "ServiceAccount", "name": DNS, "namespace": amb.espaco}
    http = lambda caminho, porta: {"httpGet": {"path": caminho, "port": porta}, "periodSeconds": 10}  # noqa: E731
    return [
        {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta, "automountServiceAccountToken": False},
        {
            "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRole", "metadata": {"name": nome},
            "rules": [
                {"apiGroups": [""], "resources": ["namespaces", "services"], "verbs": ["list", "watch"]},
                {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["list", "watch"]},
            ],
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding", "metadata": {"name": nome},
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": nome},
            "subjects": [conta],
        },
        {
            "apiVersion": "v1", "kind": "Service", "metadata": meta,
            "spec": {
                "ports": [
                    {"name": f"dns-{p.lower()}", "port": 53, "protocol": p, "targetPort": 1053} for p in ("UDP", "TCP")
                ],
                "selector": {NOME: DNS},
            },
        },
        {
            "apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta,
            "spec": {
                "progressDeadlineSeconds": PRAZO,
                "replicas": 2,
                "revisionHistoryLimit": 3,
                "selector": {"matchLabels": {NOME: DNS}},
                "template": {
                    "metadata": {"labels": {NOME: DNS}},
                    "spec": {
                        "automountServiceAccountToken": True,
                        "containers": [{
                            "name": DNS,
                            "image": DNS_IMAGEM,
                            "imagePullPolicy": "IfNotPresent",
                            "args": ["-conf", "/etc/coredns/Corefile"],
                            "livenessProbe": http("/health", 8080) | {"initialDelaySeconds": 30},
                            "readinessProbe": http("/ready", 8181),
                            "resources": recursos(96, "0.25"),
                            # O binario traz a capacidade de ficheiro, como o do Caddy: sem ela
                            # nao executa. Escuta na 1053 e nunca a exerce.
                            "securityContext": endurecimento(65532, 65532, ("NET_BIND_SERVICE",)),
                            "volumeMounts": [
                                {"mountPath": "/etc/coredns", "name": "configuracao", "readOnly": True}
                            ],
                        }],
                        "dnsPolicy": "Default",
                        "enableServiceLinks": False,
                        "securityContext": do_pod(65532),
                        "serviceAccountName": DNS,
                        "volumes": [{"configMap": {"name": f"{DNS}-ficheiros"}, "name": "configuracao"}],
                    },
                },
            },
        },
    ]


def redes_de(servicos: dict[str, fonte.Servico]) -> list[str]:
    return sorted({r for s in servicos.values() for r in s.redes} - {"edge"})


def com_saida(raiz: Path, amb: Ambiente = STAGING) -> set[str]:
    """Os servicos cuja lista de saidas tem destinos."""
    return {n for n, d in fonte.destinos(raiz, amb).items() if d and n != PROXY}


def compor(raiz: Path, amb: Ambiente = STAGING) -> dict[str, str]:
    """{caminho relativo: texto} de tudo o que se gera para um ambiente."""
    servicos = fonte.ler(raiz, amb)
    for (nome, chave), (antes, _) in amb.literais.items():
        if servicos[nome].literais.get(chave) != antes:
            raise fonte.FormaDesconhecida(f"`{nome}`: `{chave}` ja nao e `{antes}` no compose")
    for nome, argumento in amb.comandos:
        if argumento not in (servicos[nome].comando or ()):
            raise fonte.FormaDesconhecida(f"`{nome}`: ja nao leva `{argumento}`")
    saem = com_saida(raiz, amb)
    classificacao = valores.Classificacao(raiz, servicos, valores.Configuracao(raiz, amb=amb))
    cabecalho = _CABECALHO.format(compose=amb.compose)
    texto = lambda valor: yaml_estrito.escrever(valor, cabecalho)  # noqa: E731
    resultado = {
        f"{amb.manifestos}/00-espaco.yaml": texto(espaco(amb)),
        f"{amb.manifestos}/10-rede.yaml": texto(_lista(politicas(redes_de(servicos), amb, GESTAO in servicos))),
        f"{amb.manifestos}/20-dns.yaml": texto(_lista(resolvedor(amb))),
        amb.borda: compor_borda(raiz, amb),
    }
    if amb.saidas:
        resultado[amb.envoy] = compor_envoy(raiz)
    # KAM-280: os `CronJob` do inventario dos *jobs*, todos num ficheiro.
    from . import jobs

    resultado[jobs.manifesto(amb)] = texto(jobs.compor(raiz, servicos, amb))
    for nome, servico in servicos.items():
        meus = [v for v, _, so_leitura in servico.volumes if not v.startswith(".") and not so_leitura]
        moldes, chaves = [], None
        if servico.com_lancador:
            corpo, chaves = valores.molde(servico, classificacao)
            moldes = [configmap_do_molde(nome, corpo, amb)]
        resultado[f"{amb.manifestos}/{nome}.yaml"] = texto(_lista([
            *(_volume(v, amb) for v in meus),
            *moldes,
            _servico_de_nomes(nome, servico.porta_publica, amb),
            implantacao(raiz, servico, nome in saem, chaves, amb),
        ]))
    return resultado


def compor_envoy(raiz: Path) -> str:
    """O proxy de `staging`, pelo gerador de `prod` e com a lista propria. `prod` usa o do compose."""
    with tempfile.TemporaryDirectory() as pasta:
        alvo = Path(pasta) / compose_lint.ALLOWLIST
        alvo.parent.mkdir(parents=True)
        alvo.write_text((raiz / SAIDAS).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        texto = envoy.compor(Path(pasta))
    cabeca, corte, corpo = texto.partition("admin:\n")
    if not corte:
        raise fonte.FormaDesconhecida("o gerador do Envoy mudou de forma")
    return _CABECALHO_DO_ENVOY + "\nadmin:\n" + corpo


#: O que a borda do cluster tem a mais do que a do compose: confia no cabecalho de quem lhe fala
#: de uma rede privada. De fora so o Traefik la chega (a politica `entrada`); os servicos da
#: rede `app` tambem, como no compose, e esses ja falam directamente com o `onboarding-web`.
CONFIANCA = "\tservers {\n\t\ttrusted_proxies static private_ranges\n\t}\n"


def compor_borda(raiz: Path, amb: Ambiente) -> str:
    texto = (raiz / amb.borda_do_compose).read_text(encoding="utf-8")
    marca = "\tauto_https off\n"
    if texto.count(marca) != 1:
        raise fonte.FormaDesconhecida("a borda do compose ja nao tem um `auto_https off`")
    aviso = "# GERADO por `python -m k3s_staging gerar` da borda do compose: o resto do texto e o dela.\n#\n"
    return aviso + texto.replace(marca, marca + CONFIANCA)


def destinos_do_proxy(raiz: Path) -> set[str]:
    return {str(d["fqdn"]) for d in load_file(raiz / SAIDAS).get("destinos") or []}


def gerar(raiz: Path, *, escrever: bool, amb: Ambiente = STAGING) -> list[str]:
    """Os ficheiros que divergem do gerado (e que ficam escritos, se `escrever`)."""
    novo = compor(raiz, amb)
    mudados = [
        c for c, t in novo.items() if not (raiz / c).is_file() or (raiz / c).read_text(encoding="utf-8") != t
    ]
    a_mais = [
        f for f in sorted((raiz / amb.manifestos).glob("*"))
        if f.relative_to(raiz).as_posix() not in novo
    ]
    if escrever:
        for caminho in mudados:
            (raiz / caminho).parent.mkdir(parents=True, exist_ok=True)
            (raiz / caminho).write_text(novo[caminho], encoding="utf-8", newline="\n")
        for ficheiro in a_mais:
            ficheiro.unlink()
    return mudados + [f.relative_to(raiz).as_posix() for f in a_mais]
