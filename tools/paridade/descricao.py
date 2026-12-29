"""O que cada ambiente diz que corre, lido dos ficheiros do repositório.

**Lê-se o compose, e não os manifestos.** Os dois ambientes correm em k3s (decisão 2 do
fundador, 2026-12-23) e os manifestos de cada um geram-se do compose dele; o `k3s_staging`
já falha se um serviço aparecer só de um lado. Os jobs de produção são a excepção: o
inventário é o de `staging`, e o que lá corre é o que o manifesto de produção agenda.

Só o que está escrito: não se liga a servidor nenhum.
"""

from __future__ import annotations

import ast
import dataclasses
import re
from pathlib import Path

from compose_prod.lint import _ambiente
from k3s_staging import yaml_estrito
from kamba_yaml import load_file
from supply_chain import compose

STAGING = "infra/compose/docker-compose.staging.yml"
PROD = "infra/compose/docker-compose.prod.yml"
JOBS_STAGING = "infra/k3s/staging/jobs.yaml"
#: Os `CronJob` de produção, gerados do inventário de cima (KAM-428).
JOBS_PROD = "infra/k3s/prod/manifestos/30-jobs.yaml"
#: Uma fonte só para os dois ambientes: a linha conta onde o serviço que a consome existir.
SUBSCRICOES = "db/subscricoes.py"
BORDA_STAGING = "infra/compose/staging/Caddyfile"
BORDA_PROD = "infra/compose/caddy/Caddyfile"
#: Onde o TLS de `staging` termina: o `Ingress` do cluster, e não a borda.
ENTRADA_STAGING = "infra/k3s/instalacao/manifestos/rota-publica.yaml"
ENTRADA_PROD = "infra/k3s/prod/rota.yaml"

EIXOS = ("servico", "rede", "variavel", "subscricao", "job", "rota")

#: A mensagem de um `${X:?...}` é para quem opera e difere sempre; o que conta é ser obrigatória.
_MENSAGEM = re.compile(r"(\$\{\w+:\?)[^}]*\}")
#: Um caminho escrito na própria directiva, e um matcher com nome (que pode não ter caminho).
_ROTA = re.compile(r"^\s*(?:handle|handle_path|route|reverse_proxy|respond|redir)\s+(/[^\s{]*|@[^\s{]+)", re.M)
#: `path` numa linha com o nome (`@x path /a /b`) ou dentro do bloco dele.
_CAMINHOS = re.compile(r"^\s*(?:@\S+\s+)?path\s+(.+)$", re.M)


class NaoSeLeu(ValueError):
    """Um ficheiro que não se lê não pode parecer uma pilha igual."""


@dataclasses.dataclass(frozen=True)
class Ambiente:
    """Por eixo, `nome -> valor`. Dois ambientes são iguais num nome se o valor for igual."""

    eixos: dict[str, dict[str, str]]


def _texto(raiz: Path, relativo: str) -> str:
    try:
        return (raiz / relativo).read_text(encoding="utf-8")
    except OSError as erro:
        raise NaoSeLeu(f"{relativo}: {erro.strerror}") from erro


def _normalizar(nome: str, valor: str, ambiente: str) -> str:
    """`${NOME:?texto}` fica `${*:?}`: a tabela diz a forma uma vez, e serve a várias variáveis."""
    valor = _MENSAGEM.sub(r"\1}", valor.strip().strip("\"'")).replace("${" + nome + ":", "${*:")
    return "<o nome do ambiente>" if valor == ambiente else valor


def _pilha(raiz: Path, relativo: str, ambiente: str) -> tuple[dict, dict, dict]:
    _texto(raiz, relativo)
    ficheiro = compose.ler(raiz / relativo, raiz)
    servicos = {nome: "existe" for nome in ficheiro.servicos}
    variaveis = {
        f"{nome}:{variavel}": _normalizar(variavel, valor, ambiente)
        for nome, (_, chaves) in ficheiro.servicos.items()
        for variavel, valor in _ambiente(ficheiro, chaves).items()
    }
    topo = ficheiro.documento.mapa(ficheiro.documento.raiz)
    redes = {nome: "existe" for nome in ficheiro.documento.mapa(topo["networks"])} if "networks" in topo else {}
    return servicos, redes, variaveis


def _subscricoes(raiz: Path, servicos: dict[str, str]) -> dict[str, str]:
    """As `LINHAS` do ficheiro. As outras subscrições vêm das migrações, iguais nos dois lados.

    Um consumidor que não é serviço de nenhum dos ambientes levanta: a linha desaparecia dos dois
    lados, e a tabela não a mostrava.
    """
    conhecidos = {n for c in (STAGING, PROD) for n in compose.ler(raiz / c, raiz).servicos}
    for no in ast.parse(_texto(raiz, SUBSCRICOES)).body:
        if isinstance(no, ast.Assign) and any(getattr(a, "id", None) == "LINHAS" for a in no.targets):
            linhas = ast.literal_eval(no.value)
            sem_servico = sorted({c for c, *_ in linhas if c.replace("_", "-") not in conhecidos})
            if sem_servico:
                raise NaoSeLeu(f"{SUBSCRICOES}: consumidores que não são serviço de nenhum compose: {sem_servico}")
            return {
                f"{consumer}:{tipo}": f"versao_max={versao} finalidade={finalidade} exige_ordem={ordem}"
                for consumer, tipo, versao, finalidade, ordem in linhas
                if consumer.replace("_", "-") in servicos
            }
    raise NaoSeLeu(f"{SUBSCRICOES}: sem `LINHAS`")


def _agendados_em_producao(raiz: Path) -> set[str]:
    """Os `CronJob` do manifesto que não estão parados (`suspend: true`)."""
    if not (raiz / JOBS_PROD).exists():
        return set()
    return {
        objecto["metadata"]["name"]
        for objecto in yaml_estrito.ler(_texto(raiz, JOBS_PROD))["items"]
        if objecto["kind"] == "CronJob" and objecto["spec"].get("suspend") is not True
    }


def _jobs(raiz: Path, servicos: dict[str, str], agendados: set[str] | None = None) -> dict[str, str]:
    """Só os que correm: agendados, dentro de um agendado, ou no ciclo de um serviço da pilha."""
    entradas = load_file(raiz / JOBS_STAGING)["jobs"]
    if agendados is None:
        agendados = {e["nome"] for e in entradas if e["estado"] == "agendado"}
    return {
        e["nome"]: "corre"
        for e in entradas
        if (e["estado"] == "agendado" and e["nome"] in agendados)
        or (e["estado"] == "dentro_de" and e.get("job") in agendados)
        or (e["estado"] == "ciclo_proprio" and e.get("servico") in servicos)
    }


def por_agendar(raiz: Path) -> dict[str, str]:
    """Os que não correm em lado nenhum, com a razão que o inventário já escreve: não se copia."""
    return {
        e["nome"]: " ".join(str(e.get("razao") or "").split())
        for e in load_file(raiz / JOBS_STAGING)["jobs"]
        if e["estado"] == "por_agendar"
    }


def _rotas(raiz: Path, borda: str, entrada: str) -> dict[str, str]:
    texto = "\n".join(linha for linha in _texto(raiz, borda).split("\n") if not linha.lstrip().startswith("#"))
    caminhos = set(_ROTA.findall(texto))
    for linha in _CAMINHOS.findall(texto):
        caminhos.update(linha.split())
    if not caminhos:
        raise NaoSeLeu(f"{borda}: nenhuma rota")
    rotas = {caminho: "servida" for caminho in caminhos}
    na_borda = re.search(r"^\s*tls\s", texto, re.M) or "auto_https off" not in texto
    no_cluster = (raiz / entrada).exists() and re.search(r"^\s*tls:", _texto(raiz, entrada), re.M)
    if na_borda or no_cluster:
        rotas["https"] = "servida"
    return rotas


def staging(raiz: Path) -> Ambiente:
    servicos, redes, variaveis = _pilha(raiz, STAGING, "staging")
    return Ambiente({
        "servico": servicos, "rede": redes, "variavel": variaveis,
        "subscricao": _subscricoes(raiz, servicos),
        "job": _jobs(raiz, servicos),
        "rota": _rotas(raiz, BORDA_STAGING, ENTRADA_STAGING),
    })


def producao(raiz: Path) -> Ambiente:
    servicos, redes, variaveis = _pilha(raiz, PROD, "prod")
    return Ambiente({
        "servico": servicos, "rede": redes, "variavel": variaveis,
        "subscricao": _subscricoes(raiz, servicos),
        "job": _jobs(raiz, servicos, _agendados_em_producao(raiz)),
        "rota": _rotas(raiz, BORDA_PROD, ENTRADA_PROD),
    })
