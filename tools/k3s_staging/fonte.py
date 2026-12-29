"""O que o compose de um ambiente diz de cada servico, ja resolvido.

O compose fica a fonte de verdade: aqui so se le. Uma forma que este leitor nao
segue levanta, para que nenhuma propriedade se perca calada pelo caminho.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from compose_prod import segredos
from kamba_yaml import load_file
from supply_chain import arvore_yaml
from supply_chain import compose as compose_mod

from .ambiente import PROD as PRODUCAO
from .ambiente import STAGING, Ambiente

COMPOSE = STAGING.compose
PROD = PRODUCAO.compose
LISTA = STAGING.lista
BASE_DO_COMPOSE = "infra/compose"

#: As chaves de servico que se sabe traduzir. Uma nova avermelha, em vez de se perder.
CHAVES = frozenset({
    "image", "build", "command", "entrypoint", "environment", "user", "group_add", "tmpfs", "volumes",
    "networks", "mem_limit", "memswap_limit", "cpus", "deploy", "healthcheck", "depends_on", "cap_add", "cap_drop",
    "security_opt", "read_only", "restart", "logging", "ports", "profiles", "init", "stop_grace_period",
    segredos.CHAVE,
})

#: Os utilizadores por nome: o uid e o gid das imagens oficiais do Node e do Python.
GRUPO_POR_NOME = {"node": 1000, "nobody": 65534}

#: A entrada de origem das imagens que o compose de `prod` nao lanca pelo lancador.
#: O `com-pagamentos`, o `pay` e o `worker-canal-hnd` sairam daqui com o KAM-428, que os pos no
#: compose de `prod` a arrancar pelo lancador, como o `gwy` com o KAM-293.
#: O `com-reembolsos` (KAM-404) nao esta no compose de `prod`, e arranca como o `com-pagamentos`.
#: O `gwy-canais` (KAM-515) tambem nao, e arranca como o `gwy`; o `alertas-sms` (KAM-527), como o `onboarding-web`.
ENTRADAS = {
    "registo-pg": (),
    **dict.fromkeys(("com-reembolsos", "gwy-canais", "alertas-sms"), ("/usr/local/bin/docker-entrypoint.sh",)),
}
#: KAM-531: os que correm sem segredos, e por isso sem o lancador, com a `entrypoint` do compose no lugar da entrada da imagem.
SO_COM_A_PROPRIA = frozenset({"antivirus"})
LANCADOR = ("/bin/sh", segredos.LANCADOR_NO_CONTENTOR)
#: Os servicos com `init: true` em `prod`, que o gerador traduz por um espaco de processos partilhado.
COM_INIT = frozenset({"queue"})
#: Os segundos nomes que o compose da a um servico, e que o cluster nao tem. Cada um pede uma linha no
#: `literais` do `ambiente.py`, com o nome que o substitui; um novo avermelha.
ALIASES = {("onboarding-lote", "onboarding-lote-interno")}
#: O que o compose de `prod` monta para o lancador, e que no cluster vem do `montagem_dos_segredos`.
DO_LANCADOR = frozenset({segredos.LANCADOR_NO_CONTENTOR, segredos.FICHEIRO_NO_CONTENTOR})


class FormaDesconhecida(ValueError):
    """O compose diz uma coisa que os manifestos nao sabem dizer."""


@dataclasses.dataclass(frozen=True)
class Servico:
    nome: str
    imagem: str | None
    dockerfile: str | None
    uid: int
    gid: int
    grupos: tuple[int, ...]
    entrada: tuple[str, ...]
    comando: tuple[str, ...] | None
    #: Os valores literais, e os que o deploy da (com `${...}` por interpolar).
    literais: dict[str, str]
    do_deploy: dict[str, str]
    tmpfs: tuple[tuple[str, str | None], ...]
    #: (origem, destino, so de leitura)
    volumes: tuple[tuple[str, str, bool], ...]
    redes: tuple[str, ...]
    memoria_mib: int
    cpus: str
    replicas: int
    sonda: tuple[str, ...]
    sonda_em_shell: bool
    sonda_tempos: dict[str, int]
    acrescenta: tuple[str, ...]
    so_de_leitura: bool
    retira: tuple[str, ...]
    sem_novos_privilegios: bool
    perfis: tuple[str, ...]
    porta_publica: int | None
    #: O `stop_grace_period`: quanto se espera entre o `SIGTERM` e a morte. `None` sao os 30 s do Kubernetes.
    prazo_de_saida: int | None = None

    @property
    def com_lancador(self) -> bool:
        return bool(self.do_deploy)

    @property
    def sonda_http(self) -> tuple[str, int] | None:
        """(caminho, porta) do GET que a sonda do compose faz a si mesma, se o `kubelet` o pode fazer.

        KAM-421 (decisao do fundador de 2026-12-22, «A: sondas httpGet»): um `exec` por sonda
        custava um `runc exec` e um `node` ou um `python` inteiro de 10 em 10 s por contentor.
        So quando o servico escuta em todas as interfaces (`HOST: 0.0.0.0`): o `kubelet` chega
        pelo IP do Pod, e um servico preso ao 127.0.0.1 (o admin do Caddy, o Prometheus) nao
        lhe responde — esse fica com o `exec`.
        """
        if self.literais.get("HOST") != "0.0.0.0":
            return None
        texto = " ".join(self.sonda)
        url = re.search(r"http://127\.0\.0\.1:(\d+|\{porta\})(/[^'\"\s)]*)", texto)
        if url:
            porta = url[1]
            if porta == "{porta}":
                omissao = re.search(r"get\('PORT', '(\d+)'\)", texto)
                if omissao is None:
                    return None
                porta = self.literais.get("PORT") or omissao[1]
            return url[2], int(porta)
        tcp = re.search(r"GET (/\S*) HTTP.*/dev/tcp/127\.0\.0\.1/(\d+)", texto)
        return (tcp[1], int(tcp[2])) if tcp else None


class Leitor:
    """Um ficheiro de compose, com os escalares como o YAML os da."""

    def __init__(self, raiz: Path, relativo: str) -> None:
        self.compose = compose_mod.ler(raiz / relativo, raiz)
        self.doc = self.compose.documento
        self.linhas = (raiz / relativo).read_text(encoding="utf-8").split("\n")

    def no(self, chaves: dict, nome: str):
        return self.doc.resolver(chaves[nome]) if nome in chaves else None

    def escalar(self, no) -> str:
        no = self.doc.resolver(no)
        if no.filhos:
            raise FormaDesconhecida(f"linha {no.linha}: esperava um escalar")
        if no.bloco:
            # O estilo do bloco esta na linha que o abre: `>` dobra, `|` nao.
            dobra = re.search(r"[|>][+-]?$", self.linhas[no.linha - 1].rstrip())
            if dobra is None:
                raise FormaDesconhecida(f"linha {no.linha}: bloco sem `|` nem `>`")
            valor = no.valor if dobra[0][0] == "|" else " ".join(no.valor.split("\n"))
        else:
            valor = no.valor.strip()
            if valor[:1] == '"':
                valor = json.loads(valor)
            elif valor[:1] == "'":
                valor = valor[1:-1].replace("''", "'")
        return valor

    def lista(self, chaves: dict, nome: str) -> list[str]:
        no = self.no(chaves, nome)
        if no is None:
            return []
        if no.filhos:
            return [self.escalar(f) for f in no.filhos]
        valor = no.valor.strip()
        if valor.startswith("["):
            return json.loads(valor)
        raise FormaDesconhecida(f"linha {no.linha}: `{nome}` nao e lista")

    def mapa(self, chaves: dict, nome: str) -> dict:
        return self.doc.mapa(chaves[nome]) if nome in chaves else {}


def _inteiro(texto: str, sufixos: dict[str, int], o_que: str) -> int:
    achado = re.fullmatch(r"(\d+)([a-z]*)", texto)
    if achado is None or achado[2] not in sufixos:
        raise FormaDesconhecida(f"{o_que}: `{texto}`")
    return int(achado[1]) * sufixos[achado[2]]


def _mib(texto: str) -> int:
    return _inteiro(texto, {"m": 1, "g": 1024}, "memoria")


def _segundos(texto: str) -> int:
    return _inteiro(texto, {"s": 1, "m": 60}, "duracao")


def cmd_do_dockerfile(raiz: Path, dockerfile: str) -> tuple[str, ...]:
    achados = re.findall(r"(?m)^CMD (\[.*\])$", (raiz / dockerfile).read_text(encoding="utf-8"))
    if len(achados) != 1:
        raise FormaDesconhecida(f"{dockerfile}: {len(achados)} CMD em JSON")
    return tuple(json.loads(achados[0]))


def _utilizador(texto: str) -> tuple[int, int]:
    nome, _, grupo = texto.partition(":")
    uid = int(nome) if nome.isdigit() else segredos.UID_POR_NOME[nome]
    if grupo:
        return uid, int(grupo)
    if nome not in GRUPO_POR_NOME:
        raise FormaDesconhecida(f"utilizador `{texto}` sem grupo conhecido")
    return uid, GRUPO_POR_NOME[nome]


def _tmpfs(texto: str) -> tuple[str, str | None]:
    caminho, _, opcoes = texto.partition(":")
    tamanho = next((o[5:] for o in opcoes.split(",") if o.startswith("size=")), None)
    return caminho, None if tamanho is None else f"{_mib(tamanho)}Mi"


def entradas_de_prod(raiz: Path) -> dict[str, tuple[str, ...]]:
    """O que cada servico de `prod` corre depois do lancador: a entrada da imagem dele."""
    leitor = Leitor(raiz, PROD)
    resultado = {}
    for nome, (_, chaves) in leitor.compose.servicos.items():
        # O `$$` e o `$` escapado da interpolacao do compose: o manifesto leva o `$` (KAM-257).
        entrada = tuple(x.replace("$$", "$") for x in leitor.lista(chaves, "entrypoint"))
        if entrada:
            if nome in SO_COM_A_PROPRIA:
                continue
            if entrada[:2] != LANCADOR:
                raise FormaDesconhecida(f"{PROD}: `{nome}` com uma entrada que nao e o lancador")
            resultado[nome] = entrada[2:]
    return resultado


def nomes(raiz: Path, amb: Ambiente = STAGING) -> set[str]:
    """Todos os servicos do compose do ambiente, os de perfil incluidos."""
    return set(Leitor(raiz, amb.compose).compose.servicos)


def ler(raiz: Path, amb: Ambiente = STAGING) -> dict[str, Servico]:
    """Os servicos com manifesto: todos menos os da lista `fora`."""
    leitor = Leitor(raiz, amb.compose)
    de_prod = entradas_de_prod(raiz)
    fora = lista(raiz, amb)[0]
    return {
        nome: _servico(leitor, raiz, nome, chaves, de_prod)
        for nome, (_, chaves) in leitor.compose.servicos.items() if nome not in fora
    }


def _servico(leitor: Leitor, raiz: Path, nome: str, chaves: dict, de_prod: dict) -> Servico:
    a_mais = set(chaves) - CHAVES
    if a_mais:
        raise FormaDesconhecida(f"`{nome}`: chaves que nao se sabe traduzir: {sorted(a_mais)}")

    if "init" in chaves and nome not in COM_INIT:
        raise FormaDesconhecida(f"`{nome}`: `init` que o gerador nao traduz")

    def texto(chave: str, omissao: str = "") -> str:
        return leitor.escalar(chaves[chave]) if chave in chaves else omissao

    imagem = None
    if "image" in chaves:
        imagem, _ = compose_mod.resolver_interpolacao(texto("image"))
        if imagem is None:
            raise FormaDesconhecida(f"`{nome}`: imagem sem omissao")
    dockerfile = leitor.escalar(leitor.mapa(chaves, "build")["dockerfile"]) if "build" in chaves else None
    # Em `prod` os segredos estao num bloco a parte (KAM-260), para nao ficarem no `docker inspect`.
    ambiente = {
        k: leitor.escalar(v).replace("$$", "\0")
        for bloco in ("environment", segredos.CHAVE) for k, v in leitor.mapa(chaves, bloco).items()
    }
    do_deploy = {k: v.replace("\0", "$$") for k, v in ambiente.items() if "$" in v}
    literais = {k: v.replace("\0", "$") for k, v in ambiente.items() if "$" not in v}

    comando = tuple(x.replace("$$", "$") for x in leitor.lista(chaves, "command")) or None
    entrada: tuple[str, ...] = ()
    if do_deploy:
        if nome not in de_prod and nome not in ENTRADAS:
            raise FormaDesconhecida(f"`{nome}`: sem entrada conhecida para o lancador")
        entrada = LANCADOR + (de_prod[nome] if nome in de_prod else ENTRADAS[nome])
        if comando is None:
            if dockerfile is None:
                raise FormaDesconhecida(f"`{nome}`: sem comando e sem Dockerfile")
            comando = cmd_do_dockerfile(raiz, dockerfile)
    propria = tuple(x.replace("$$", "$") for x in leitor.lista(chaves, "entrypoint"))
    if propria[:2] == LANCADOR:
        propria = propria[2:]
    if propria and nome in SO_COM_A_PROPRIA and not do_deploy:
        entrada = propria
    elif propria and (not do_deploy or propria != entrada[len(LANCADOR):]):
        # KAM-257: o `seaweedfs` de `staging` tem a entrada de `prod` sem o lancador, porque o
        # compose de `staging` da os segredos pelo `environment`. O manifesto usa a de `prod`;
        # uma de `staging` diferente era um arranque que o k3s nao corria.
        raise FormaDesconhecida(f"`{nome}`: a `entrypoint` de staging nao e a de prod sem o lancador")

    saude = leitor.mapa(chaves, "healthcheck")
    # A sonda de `prod` que precisa dos segredos passa ja pelo lancador; no cluster e o gerador que
    # lho poe a frente (`gerar._sonda`), e uma vez chega.
    teste = [x.removeprefix(" ".join(LANCADOR) + " ") for x in leitor.lista(saude, "test")]
    if teste[0] not in ("CMD", "CMD-SHELL"):
        raise FormaDesconhecida(f"`{nome}`: sonda `{teste[0]}`")
    volumes = _volumes(leitor, nome, chaves)
    portas = leitor.lista(chaves, "ports")
    if portas not in ([], ["443:8443"]):
        raise FormaDesconhecida(f"`{nome}`: portas {portas}")
    uid, gid = _utilizador(texto("user"))
    return Servico(
        nome=nome, imagem=imagem, dockerfile=dockerfile, uid=uid, gid=gid,
        grupos=tuple(int(x) for x in leitor.lista(chaves, "group_add")),
        entrada=entrada, comando=comando, literais=literais, do_deploy=do_deploy,
        tmpfs=tuple(_tmpfs(x) for x in leitor.lista(chaves, "tmpfs")), volumes=tuple(volumes),
        redes=_redes(leitor, nome, chaves), memoria_mib=_mib(texto("mem_limit")), cpus=texto("cpus"),
        replicas=int(leitor.escalar(leitor.mapa(chaves, "deploy")["replicas"])) if "deploy" in chaves else 1,
        sonda=tuple(x.replace("$$", "$") for x in teste[1:]), sonda_em_shell=teste[0] == "CMD-SHELL",
        sonda_tempos={k: _segundos(leitor.escalar(saude[k])) for k in ("interval", "timeout")}
        | {"retries": int(leitor.escalar(saude["retries"]))},
        acrescenta=tuple(leitor.lista(chaves, "cap_add")), so_de_leitura=texto("read_only") == "true",
        retira=tuple(leitor.lista(chaves, "cap_drop")),
        sem_novos_privilegios="no-new-privileges:true" in leitor.lista(chaves, "security_opt"),
        perfis=tuple(leitor.lista(chaves, "profiles")), porta_publica=8443 if portas else None,
        prazo_de_saida=_segundos(texto("stop_grace_period")) if "stop_grace_period" in chaves else None,
    )


def _redes(leitor: Leitor, nome: str, chaves: dict) -> tuple[str, ...]:
    """Uma lista de nomes, ou um mapa de nome para opcoes (um `aliases:`, que o cluster nao tem)."""
    no = leitor.no(chaves, "networks")
    if no is not None and no.filhos and all(f.chave is not None for f in no.filhos):
        redes = leitor.mapa(chaves, "networks")
        for rede, valor in redes.items():
            opcoes = leitor.doc.mapa(valor) if leitor.doc.resolver(valor).filhos else {}
            segundos = {(nome, x) for x in leitor.lista(opcoes, "aliases")}
            if set(opcoes) - {"aliases"} or segundos - ALIASES:
                raise FormaDesconhecida(f"`{nome}`: opcoes da rede `{rede}` que o cluster nao tem")
        return tuple(redes)
    return tuple(leitor.lista(chaves, "networks"))


def _volumes(leitor: Leitor, nome: str, chaves: dict) -> list[tuple[str, str, bool]]:
    """(origem, destino, so de leitura), sem o que o lancador de `prod` monta."""
    no = leitor.no(chaves, "volumes")
    volumes = []
    for bruto in no.filhos if no is not None else ():
        item = leitor.doc.resolver(bruto)
        if item.filhos:
            campos = leitor.doc.mapa(item)
            if set(campos) - {"type", "source", "target", "read_only", "bind"}:
                raise FormaDesconhecida(f"`{nome}`: volume com {sorted(campos)}")
            origem, destino = leitor.escalar(campos["source"]), leitor.escalar(campos["target"])
            so_leitura = "read_only" in campos and leitor.escalar(campos["read_only"]) == "true"
        else:
            texto = leitor.escalar(item)
            partes = texto.split(":")
            if len(partes) not in (2, 3) or partes[2:] not in ([], ["ro"]):
                raise FormaDesconhecida(f"`{nome}`: volume `{texto}`")
            origem, destino, so_leitura = partes[0], partes[1], len(partes) == 3
        if destino in DO_LANCADOR:
            continue
        if "$" in origem:
            raise FormaDesconhecida(f"`{nome}`: volume `{origem}`")
        volumes.append((origem, destino, so_leitura))
    return volumes


def destinos(raiz: Path, amb: Ambiente = STAGING) -> dict[str, frozenset[str]]:
    """Os FQDN que cada servico declara na lista dele (`infra/egress/` e `services/*/egress.yaml`).

    Um destino com `so_em` so conta no ambiente que nomeia.
    """
    resultado = {}
    ficheiros = [*(raiz / "infra" / "egress").glob("*.yaml"), *(raiz / "services").glob("*/egress.yaml")]
    for ficheiro in sorted(ficheiros):
        dados = load_file(ficheiro)
        if dados.get("por_omissao") != "negar":
            raise FormaDesconhecida(f"{ficheiro.name}: `por_omissao` nao e `negar`")
        resultado[str(dados["servico"])] = frozenset(
            str(d["fqdn"]) for d in dados.get("destinos") or [] if d.get("so_em", amb.nome) == amb.nome
        )
    return resultado


def lista(raiz: Path, amb: Ambiente = STAGING) -> tuple[dict[str, str], dict[str, str]]:
    """(os servicos sem manifesto, os que correm por ligar), cada um com a razao."""
    dados = load_file(raiz / amb.lista)
    return tuple(  # type: ignore[return-value]
        {str(x["nome"]): str(x["razao"]) for x in dados.get(chave) or []} for chave in ("fora", "por_ligar")
    )
