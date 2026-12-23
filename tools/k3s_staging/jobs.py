"""Os *jobs* de cada ambiente: o inventario versionado e os `CronJob` que dele se geram (KAM-280).

    infra/k3s/staging/jobs.yaml          o inventario, um *job* por entrada
    infra/k3s/<ambiente>/manifestos/30-jobs.yaml   gerado: um `CronJob` por *job* agendado

Cada entrada diz o ponto de entrada (ficheiro e simbolo, e a linha calcula-se), o papel
da base, a periodicidade com a fonte, onde corre hoje e quem o chama. O `estado` e um
de tres:

    agendado      um `CronJob` deste ficheiro chama-o
    ciclo_proprio corre num servico que ja tem o seu ciclo (um `Deployment` do compose)
    dentro_de     corre dentro de outro *job* agendado (`job`)
    por_agendar   ninguem o chama aqui, e a `razao` diz porque

O `CronJob` toma de um servico do compose (o `modelo`) a imagem, o utilizador, as
pastas em memoria e a entrada pelo lancador, e de si proprio o comando, o ambiente, as
redes e o prazo. Os segredos vao num `Secret` proprio, que o `aplicar` enche so com as
variaveis que o *job* declara: e assim que o papel da base e o dele, e nao o do servico.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from pathlib import Path

from kamba_yaml import YamlSubsetError, load_file

from . import fonte, gerar, valores
from .ambiente import INVENTARIO_DOS_JOBS as INVENTARIO
from .ambiente import STAGING, Ambiente

#: O de `staging`, que o `aplicar` leva ao cluster.
MANIFESTO = f"{gerar.MANIFESTOS}/30-jobs.yaml"
ESTADOS = ("agendado", "ciclo_proprio", "dentro_de", "por_agendar")

#: O modelo dos *jobs* que correm na imagem da base (`db/Dockerfile`), que nenhum servico
#: do compose usa: o que o `aplicar` da aos passos da base (`PilhaDoCluster.na_base`).
MODELO_DA_BASE = "db"

#: Cinco campos do `cron`, sem nomes nem macros: e o que o ensaio sabe ler.
_CRON = re.compile(r"(\S+ ){4}\S+")
_NOME = re.compile(r"[a-z][a-z0-9-]{2,40}")
_REFERENCIA = re.compile(r"\$\{(\w+)(?::?[?-][^}]*)?\}")
#: Partido em dois: o `secrets_inventory uso` le um literal inteiro como pedido de segredo.
_SENHA = re.compile("KAMBA_" + r"SECRET_DB_(\w+)_PASSWORD")
_CADEIA = re.compile(r"cadeia de ligacao do (kamba_\w+)")
_OBRIGATORIA = re.compile(r"\$\{\w+:\?[^}]*\}")
#: O que tem cara de credencial da base: uma cadeia de ligacao ou uma senha.
_CREDENCIAL = re.compile(r"_DB_URL$|_PASSWORD$|DATABASE_URL$")

#: O que um Pod e um contentor de *job* podem ter. Outra chave fica por conferir, e recusa-se.
DO_POD = frozenset({
    "automountServiceAccountToken", "containers", "dnsPolicy", "enableServiceLinks", "restartPolicy",
    "securityContext", "volumes", "dnsConfig", "initContainers",
})
DO_CONTENTOR = frozenset({
    "name", "image", "imagePullPolicy", "command", "args", "env", "resources", "securityContext", "volumeMounts",
})
VOLUMES = frozenset({"configMap", "emptyDir", "projected"})

#: Um *job* nunca liga como dono da instancia.
PAPEIS_PROIBIDOS = frozenset({"admin", "postgres"})
#: Quantas tentativas um *job* que falha tem: nenhuma. A volta seguinte e a do agendamento.
TENTATIVAS = 0
#: Quantos `Job` ficam no historico, para que a falha se veja (`kubectl get jobs`).
HISTORICO_OK = 1
HISTORICO_FALHAS = 3


class InventarioInvalido(ValueError):
    """O inventario numa forma que este leitor nao segue."""


@dataclasses.dataclass(frozen=True)
class Job:
    nome: str
    estado: str
    ficheiro: str
    simbolo: str
    papeis: tuple[str, ...]
    periodicidade: str
    fonte: str
    corre_hoje: str
    quem_chama: str
    razao: str
    modelo: str | None
    comando: tuple[str, ...]
    redes: tuple[str, ...]
    ambiente: dict[str, str]
    prazo: int | None
    cron: str | None
    servico: str | None
    dentro_de: str | None = None


def _texto(entrada: Mapping, chave: str, nome: str, obrigatorio: bool = True) -> str:
    valor = entrada.get(chave)
    if valor is None and not obrigatorio:
        return ""
    if not isinstance(valor, str) or not valor.strip():
        raise InventarioInvalido(f"`{nome}`: `{chave}` em falta")
    return " ".join(valor.split())


def manifesto(amb: Ambiente) -> str:
    return f"{amb.manifestos}/30-jobs.yaml"


def ler(raiz: Path, amb: Ambiente = STAGING) -> list[Job]:
    """O inventario, com o que o ambiente troca no que cada *job* leva."""
    try:
        dados = load_file(raiz / INVENTARIO)
    except YamlSubsetError as erro:
        raise InventarioInvalido(str(erro)) from None
    if dados.get("version") != 1 or not isinstance(dados.get("jobs"), list):
        raise InventarioInvalido(f"{INVENTARIO}: sem `version: 1` e lista `jobs`")
    jobs = []
    for entrada in dados["jobs"]:
        nome = str(entrada.get("nome", ""))
        if not _NOME.fullmatch(nome):
            raise InventarioInvalido(f"nome `{nome}`")
        estado = _texto(entrada, "estado", nome)
        if estado not in ESTADOS:
            raise InventarioInvalido(f"`{nome}`: estado `{estado}`")
        agendado = estado == "agendado"
        ponto = entrada.get("ponto_de_entrada") or {}
        jobs.append(Job(
            nome=nome, estado=estado,
            ficheiro=_texto(ponto, "ficheiro", nome), simbolo=_texto(ponto, "simbolo", nome),
            papeis=tuple(str(p) for p in entrada.get("papeis") or ()),
            periodicidade=_texto(entrada, "periodicidade", nome), fonte=_texto(entrada, "fonte", nome),
            corre_hoje=_texto(entrada, "corre_hoje", nome), quem_chama=_texto(entrada, "quem_chama", nome),
            razao=_texto(entrada, "razao", nome, obrigatorio=estado == "por_agendar"),
            modelo=str(entrada["modelo"]) if agendado else None,
            comando=tuple(str(x) for x in entrada.get("comando") or ()),
            redes=tuple(str(x) for x in entrada.get("redes") or ()),
            ambiente={
                str(k): amb.literais_dos_jobs.get(str(k), str(v)) for k, v in (entrada.get("ambiente") or {}).items()
            },
            prazo=int(entrada["prazo_s"]) if agendado else None,
            cron=str(entrada["cron"]) if agendado else None,
            servico=str(entrada["servico"]) if estado == "ciclo_proprio" else None,
            dentro_de=str(entrada["job"]) if estado == "dentro_de" else None,
        ))
    return jobs


def tabela(raiz: Path) -> list[str]:
    """Uma linha por *job*: estado, nome, `ficheiro:linha` do ponto de entrada, papeis e quem chama."""
    return [
        f"{j.estado:<13} {j.nome:<36} {j.ficheiro}:{linha_do_simbolo(raiz, j) or '?'}  "
        f"[{', '.join(j.papeis) or '-'}]  {j.quem_chama}"
        for j in ler(raiz)
    ]


def agendados(jobs: list[Job]) -> list[Job]:
    return [j for j in jobs if j.estado == "agendado"]


# --------------------------------------------------------------- o manifesto


def literais_e_segredos(job: Job) -> tuple[dict[str, str], dict[str, str]]:
    """(o que vai no `env`, o que vai no `Secret`): a regra do `fonte`, com `$`."""
    segredos = {k: v for k, v in job.ambiente.items() if "$" in v}
    return {k: v for k, v in job.ambiente.items() if k not in segredos}, segredos


def molde(job: Job, modelo: fonte.Servico, classificacao: valores.Classificacao) -> tuple[str, list[str]]:
    """O molde do *job* e as chaves do Secret dos valores que ele le, pela regra dos servicos (KAM-294)."""
    _, do_deploy = literais_e_segredos(job)
    return valores.molde(dataclasses.replace(modelo, nome=job.nome, do_deploy=do_deploy), classificacao)


def cronjob(
    raiz: Path, job: Job, modelo: fonte.Servico, chaves: list[str], amb: Ambiente = STAGING,
) -> dict:
    literais, _ = literais_e_segredos(job)
    volumes: list[dict] = []
    montagens: list[dict] = []
    pares = [gerar.memoria(f"memoria-{i}", c, t) for i, (c, t) in enumerate(modelo.tmpfs)]
    # O molde do *job* e so as chaves que ele le, como num servico: o papel da base e o dele.
    pares.append(gerar.montagem_dos_segredos(f"{job.nome}-segredos", chaves, amb))
    pares.append((
        {"configMap": {"name": gerar.MARCA, "optional": False}, "name": gerar.GATILHO},
        {"mountPath": gerar.GATILHO_EM, "name": gerar.GATILHO, "readOnly": True},
    ))
    for volume, montagem in pares:
        volumes.append(volume)
        montagens.append(montagem)
    contentor = {
        "name": job.nome,
        "imagePullPolicy": "IfNotPresent",
        "command": list(modelo.entrada),
        "args": list(job.comando),
    }
    if literais:
        contentor["env"] = [{"name": k, "value": v} for k, v in sorted(literais.items())]
    contentor |= {
        "resources": gerar.recursos(modelo.memoria_mib, modelo.cpus),
        "securityContext": gerar.endurecimento(modelo.uid, modelo.gid),
        "volumeMounts": montagens,
    }
    meta: dict = {"name": job.nome, "namespace": amb.espaco, "labels": {gerar.NOME: job.nome}}
    if modelo.dockerfile:
        meta["annotations"] = {gerar.ORIGEM: modelo.dockerfile}
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": meta,
        "spec": ({"suspend": True} if job.nome in amb.suspensos else {}) | {
            "schedule": job.cron,
            "timeZone": "Etc/UTC",
            # Nunca dois ao mesmo tempo, e o que se atrasou mais do que um prazo nao arranca.
            "concurrencyPolicy": "Forbid",
            "startingDeadlineSeconds": job.prazo,
            "successfulJobsHistoryLimit": HISTORICO_OK,
            "failedJobsHistoryLimit": HISTORICO_FALHAS,
            "jobTemplate": {"spec": {
                "backoffLimit": TENTATIVAS,
                "activeDeadlineSeconds": job.prazo,
                "template": {
                    "metadata": {"labels": gerar.etiquetas(job.nome, job.redes, False)},
                    "spec": {
                        "automountServiceAccountToken": False,
                        "containers": [contentor],
                        "dnsPolicy": "None",
                        "enableServiceLinks": False,
                        # KAM-309: sem repeticao (`backoffLimit: 0`), quem perde a corrida das regras
                        # de rede do Pod novo sai com 1; a espera ganha-a antes do contentor do *job*.
                        "initContainers": [gerar.contentor_de_espera()],
                        "restartPolicy": "Never",
                        "securityContext": gerar.do_pod(modelo.gid),
                        "volumes": volumes,
                    },
                },
            }},
        },
    }


def modelo_da_base() -> fonte.Servico:
    """A imagem da base como modelo: o utilizador, a pasta em memoria, a rede e o lancador dos passos."""
    nobody = 65534
    return fonte.Servico(
        nome=MODELO_DA_BASE, imagem=None, dockerfile="db/Dockerfile", uid=nobody, gid=nobody, grupos=(),
        entrada=fonte.LANCADOR, comando=None, literais={}, do_deploy={}, tmpfs=(("/tmp", "64Mi"),), volumes=(),
        redes=("data",), memoria_mib=512, cpus="0.5", replicas=1, sonda=(), sonda_em_shell=False, sonda_tempos={},
        acrescenta=(), so_de_leitura=True, retira=("ALL",), sem_novos_privilegios=True, perfis=(), porta_publica=None,
    )


def modelos(servicos: Mapping[str, fonte.Servico]) -> dict[str, fonte.Servico]:
    return {**servicos, MODELO_DA_BASE: modelo_da_base()}


def classificacao_de(
    raiz: Path, servicos: Mapping[str, fonte.Servico], amb: Ambiente = STAGING,
) -> valores.Classificacao:
    return valores.Classificacao(raiz, servicos, valores.Configuracao(raiz, amb=amb))


def compor(raiz: Path, servicos: Mapping[str, fonte.Servico], amb: Ambiente = STAGING) -> dict:
    """Os moldes e os `CronJob`, num ficheiro so."""
    lista = []
    classificacao = classificacao_de(raiz, servicos, amb)
    todos = modelos(servicos)
    for job in agendados(ler(raiz, amb)):
        if job.modelo not in todos:
            raise InventarioInvalido(f"`{job.nome}`: o modelo `{job.modelo}` nao e um servico com manifesto")
        corpo, chaves = molde(job, todos[job.modelo], classificacao)
        lista += [
            gerar.configmap_do_molde(job.nome, corpo, amb), cronjob(raiz, job, todos[job.modelo], chaves, amb),
        ]
    return {"apiVersion": "v1", "kind": "List", "items": lista}


# -------------------------------------------------------------------- o lint


def papel_de(variavel: str) -> str | None:
    """O papel de uma senha, ou o da cadeia que o `valores` monta da senha do papel (KAM-294)."""
    if variavel == "POSTGRES_PASSWORD":
        return "admin"
    senha = _SENHA.fullmatch(variavel)
    if senha:
        return f"kamba_{senha[1].lower()}"
    composto = valores.compostos(variavel)
    papel = re.search(r"//(kamba_\w+):", composto) if composto else None
    return papel[1] if papel else None


def do_cofre(variavel: str, classificacao: valores.Classificacao) -> bool:
    """O valor existe no ambiente: no Secret dos valores, na configuracao, ou montado de uma senha."""
    return (
        variavel in classificacao.base or variavel in classificacao.configuracao.valores
        or valores.compostos(variavel) is not None
    )


def linha_do_simbolo(raiz: Path, job: Job) -> int | None:
    caminho = raiz / job.ficheiro
    if not caminho.is_file():
        return None
    for numero, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        if job.simbolo in linha:
            return numero
    return None


def varrer(raiz: Path, objectos: Mapping[str, list[dict]], servicos: Mapping[str, fonte.Servico],
           inventario: list[Job] | None = None, amb: Ambiente = STAGING) -> list[str]:
    """O inventario contra o repositorio, e os `CronJob` contra o inventario."""
    jobs = ler(raiz, amb) if inventario is None else inventario
    achados: list[str] = []
    nomes = [j.nome for j in jobs]
    achados += [f"{n}: duas entradas no inventario" for n in sorted({n for n in nomes if nomes.count(n) > 1})]
    classificacao = classificacao_de(raiz, servicos, amb)
    implantacoes = {o["metadata"]["name"] for x in objectos.values() for o in x if o["kind"] == "Deployment"}
    for job in jobs:
        if linha_do_simbolo(raiz, job) is None:
            achados.append(f"{job.nome}: `{job.simbolo}` nao esta em {job.ficheiro}")
        if job.nome in servicos:
            achados.append(f"{job.nome}: tem o nome de um servico")
        if job.estado == "ciclo_proprio" and job.servico not in implantacoes:
            achados.append(f"{job.nome}: o servico `{job.servico}` nao tem manifesto")
        if job.estado == "dentro_de" and job.dentro_de not in {j.nome for j in agendados(jobs)}:
            achados.append(f"{job.nome}: `{job.dentro_de}` nao e um job agendado")
        if job.estado != "agendado":
            continue
        if not _CRON.fullmatch(job.cron or ""):
            achados.append(f"{job.nome}: o `cron` nao tem cinco campos")
        if not job.prazo or job.prazo <= 0:
            achados.append(f"{job.nome}: sem prazo")
        if not any(job.ficheiro in x or _como_modulo(job.ficheiro) == x for x in job.comando):
            achados.append(f"{job.nome}: o comando nao chama {job.ficheiro}")
        modelo = modelos(servicos).get(job.modelo or "")
        if modelo is not None and not set(job.redes) <= set(modelo.redes) - {"edge"}:
            achados.append(f"{job.nome}: redes que o modelo nao tem")
        papeis = set()
        for chave, valor in job.ambiente.items():
            if "$" in valor and not _OBRIGATORIA.fullmatch(valor):
                # Com `:-` ou sem nada, uma credencial em falta passava calada, e o papel nao se via.
                achados.append(f"{job.nome}: `{chave}` nao e uma so variavel obrigatoria (`${{X:?...}}`)")
            for variavel in _REFERENCIA.findall(valor):
                if not do_cofre(variavel, classificacao):
                    achados.append(f"{job.nome}: `{variavel}` nao esta nos valores de {amb.nome} (o cofre nao a tem)")
                papel = papel_de(variavel)
                if papel:
                    papeis.add(papel)
                elif _CREDENCIAL.search(variavel):
                    achados.append(f"{job.nome}: `{variavel}` e uma credencial da base sem papel conhecido")
        if papeis & PAPEIS_PROIBIDOS:
            achados.append(f"{job.nome}: liga como dono da instancia")
        if papeis != set(job.papeis):
            achados.append(f"{job.nome}: o ambiente da os papeis {sorted(papeis)} e o inventario diz {sorted(job.papeis)}")
    achados += [f"{n}: suspenso, e nao e um job agendado" for n in sorted(set(amb.suspensos) - {j.nome for j in agendados(jobs)})]
    achados += cronjobs(objectos, jobs, amb)
    return achados


def _endurecido(contentor: dict) -> bool:
    contexto = contentor.get("securityContext", {})
    return (
        contexto.get("readOnlyRootFilesystem") is True
        and contexto.get("allowPrivilegeEscalation") is False
        and contexto.get("capabilities") == {"drop": ["ALL"]}
        and contexto.get("runAsNonRoot") is True
        and contexto.get("runAsUser", 0) > 0
        and contexto.get("seccompProfile") == {"type": "RuntimeDefault"}
        and bool(contentor.get("resources", {}).get("limits", {}).get("memory"))
    )


def _como_modulo(ficheiro: str) -> str:
    """`services/agr/src/kamba_agr/x.py` -> `kamba_agr.x`, como o `python -m` o chama."""
    partes = Path(ficheiro).with_suffix("").parts
    if "src" in partes:
        partes = partes[partes.index("src") + 1:]
    return ".".join(partes)


def cronjobs(objectos: Mapping[str, list[dict]], jobs: list[Job], amb: Ambiente = STAGING) -> list[str]:
    """Cada `CronJob` tem a sua linha, e as tres coisas do criterio: papel, concorrencia, prazo."""
    achados = []
    por_nome = {j.nome: j for j in agendados(jobs)}
    vistos = {o["metadata"]["name"]: o for x in objectos.values() for o in x if o["kind"] == "CronJob"}
    achados += [f"{n}: CronJob sem linha `agendado` no inventario" for n in sorted(set(vistos) - set(por_nome))]
    achados += [f"{n}: agendado no inventario e sem CronJob" for n in sorted(set(por_nome) - set(vistos))]
    for nome, objecto in sorted(vistos.items()):
        job = por_nome.get(nome)
        especificacao = objecto["spec"]
        trabalho = especificacao.get("jobTemplate", {}).get("spec", {})
        pod = trabalho.get("template", {}).get("spec", {})
        volumes = {v["name"]: v for v in pod.get("volumes", [])}
        fontes = [x for f in volumes.get("segredos", {}).get("projected", {}).get("sources", []) for x in f.items()]
        contentores = pod.get("containers", [])
        segredos_montados = [
            s["secret"].get("name") or s["secret"].get("secretName") for v in pod.get("volumes", [])
            for s in [v] + v.get("projected", {}).get("sources", []) if "secret" in s
        ]
        # As chaves que o Pod le do Secret dos valores: e por elas que o papel da base se ve.
        chaves = [
            i["key"] for x in volumes.get("segredos", {}).get("projected", {}).get("sources", [])
            for i in x.get("secret", {}).get("items", [])
        ]
        papeis_montados = {p for p in map(papel_de, chaves) if p}
        exigido = {
            "o Pod so com chaves conferidas": set(pod) <= DO_POD,
            "o contentor so com chaves conferidas": all(set(c) <= DO_CONTENTOR for c in contentores),
            "volumes so dos tipos conferidos": all(set(v) - {"name"} <= VOLUMES for v in pod.get("volumes", [])),
            "nenhum segredo alheio": set(segredos_montados) <= {amb.segredo} and len(segredos_montados) <= 1,
            "o papel da base e o declarado": job is None or papeis_montados == set(job.papeis),
            "sem $( no comando": not any(
                "$(" in x for c in contentores for x in [*c.get("command", []), *c.get("args", [])]
            ),
            "concorrencia proibida": especificacao.get("concurrencyPolicy") == "Forbid",
            "prazo": isinstance(trabalho.get("activeDeadlineSeconds"), int)
            and (job is None or trabalho["activeDeadlineSeconds"] == job.prazo),
            "prazo de arranque": isinstance(especificacao.get("startingDeadlineSeconds"), int)
            and especificacao["startingDeadlineSeconds"] > 0
            and (job is None or especificacao["startingDeadlineSeconds"] == job.prazo),
            "parado so onde a lista o diz": especificacao.get("suspend", False) is (nome in amb.suspensos),
            "sem repeticao sem limite": trabalho.get("backoffLimit") == TENTATIVAS
            and pod.get("restartPolicy") == "Never",
            "falhas no historico": especificacao.get("failedJobsHistoryLimit") == HISTORICO_FALHAS,
            # O papel da base: o `Secret` e o do *job*, e nunca o de um servico.
            # O molde do *job*, as chaves dele do Secret dos valores, e o lancador: a forma dos servicos.
            "segredo proprio": fontes[:1] == [("configMap", {"name": f"{nome}-segredos"})]
            and fontes[-1:] == [("configMap", {"name": "lancador"})]
            and [k for k, _ in fontes[1:-1]] in ([], ["secret"]),
            "espera pela base": volumes.get(gerar.GATILHO, {}).get("configMap") == {"name": gerar.MARCA, "optional": False},
            # KAM-309: a corrida das regras de rede ganha-se antes do contentor do *job*.
            "espera pela rede": pod.get("initContainers") == [gerar.contentor_de_espera()],
            "o horario": job is None or (especificacao.get("schedule"), especificacao.get("timeZone")) == (job.cron, "Etc/UTC"),
            "sem credencial do cluster": pod.get("automountServiceAccountToken") is False,
            "um contentor endurecido": len(pod.get("containers", [])) == 1 and _endurecido(pod["containers"][0]),
            "sem ligacoes por ambiente": pod.get("enableServiceLinks") is False,
            "o resolvedor do espaco": pod.get("dnsPolicy") == "None",
        }
        achados += [f"{nome}: falta {o_que}" for o_que, certo in exigido.items() if not certo]
    return achados
