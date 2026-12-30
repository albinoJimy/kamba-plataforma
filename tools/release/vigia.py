"""Avisa quando as medições do servidor de `staging` param em silêncio (KAM-608).

    python -m release vigia-das-medicoes --repositorio <dono>/<nome> --assunto <número da issue>

Corre no GitHub (`.github/workflows/vigia-das-medicoes.yaml`), e não no servidor, porque o que se quer apanhar é o servidor
calado: a chave caducada, o Pod que nunca arrancou, o *job* parado por alguém. Não precisa de nenhum acesso ao servidor nem de
uma chave guardada: usa o `github.token` da própria corrida.

Comenta na *issue* dos relatórios, uma vez por motivo, em dois casos:

1. um pedido do `infra/k3s/staging/medicoes.json` da `main` sem relatório `ESPERA` depois de o ficheiro mudar;
2. a chave dos relatórios a caducar dentro de `AVISO_DA_CHAVE`, pela data que o último relatório diz.

O repositório é público: só conta o que o dono dele escreveu, que é de quem é a chave. Códigos de saída: 0 = visto; 2 = não se
conseguiu ver ou avisar.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

from k3s_staging.no_servidor import PEDIDO

from .medir import API_DO_GITHUB, LINHA_DA_CHAVE, TITULO

#: *Proposta*: publicar e instalar uma release leva cerca de meia hora, e um lote até seis.
ESPERA = _dt.timedelta(hours=12)
#: *Proposta*: tempo para criar outra chave e pô-la, sem pressa.
AVISO_DA_CHAVE = _dt.timedelta(days=14)
QUEM_AVISA = "github-actions[bot]"
_RELATORIO = re.compile(re.escape(TITULO).replace(r"\{pedido\}", "([^`]+)"))
_CHAVE = re.compile(re.escape(LINHA_DA_CHAVE).replace(r"\{dia\}", r"(\d{4}-\d{2}-\d{2})"))


def avisos(pedidos: list[str], mudou: _dt.datetime, comentarios: list[dict], dono: str, agora: _dt.datetime) -> list[tuple[str, str]]:
    """(marca, texto) do que há para dizer e ainda não se disse."""
    nossos = [c["body"] or "" for c in comentarios if c["user"]["login"].lower() == dono.lower()]
    ditos = "\n".join(c["body"] or "" for c in comentarios if c["user"]["login"] == QUEM_AVISA)
    por_dizer = []
    relatados = {m[1] for corpo in nossos if (m := _RELATORIO.match(corpo))}
    if agora - mudou > ESPERA:
        por_dizer += [(f"pedido {p}", f"O pedido `{p}` não tem relatório. As medições podem estar paradas: runbook "
                       "`docs/runbooks/deploy-e-reversao.md` §6.5.") for p in pedidos if p not in relatados]
    datas = [m[1] for corpo in nossos if _RELATORIO.match(corpo) and (m := _CHAVE.search(corpo))]
    if datas and _dt.datetime.fromisoformat(datas[-1]).replace(tzinfo=_dt.timezone.utc) - agora < AVISO_DA_CHAVE:
        por_dizer.append((f"chave {datas[-1]}", f"A chave que escreve estes relatórios caduca a {datas[-1]}. Sem outra, as medições "
                          "param: runbook `docs/runbooks/deploy-e-reversao.md` §6.5."))
    return [(m, t) for m, t in por_dizer if _marca(m) not in ditos]


def _marca(motivo: str) -> str:
    return f"<!-- vigia: {motivo} -->"


def _pedir(caminho: str, corpo: dict | None = None) -> object:
    pedido = urllib.request.Request(
        f"{API_DO_GITHUB}/{caminho}", data=None if corpo is None else json.dumps(corpo).encode("utf-8"),
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json",
                 "User-Agent": "kamba-vigia", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(pedido, timeout=30) as resposta:  # noqa: S310 — o URL começa pela constante
        return json.loads(resposta.read())


def vigiar(raiz: Path, repositorio: str, assunto: int, agora: _dt.datetime | None = None, pedir=_pedir) -> int:
    try:
        pedidos = [x["pedido"] for x in json.loads((raiz / PEDIDO).read_text(encoding="utf-8"))]
        # A primeira linha da `main`: a data é a da fusão, e não a do commit escrito dias antes num ramo.
        mudou = subprocess.run(["git", "-C", str(raiz), "log", "-1", "--first-parent", "--format=%cI", "--", str(PEDIDO)],
                               capture_output=True, text=True, check=True).stdout.strip()
        caminho, comentarios, pagina = f"repos/{repositorio}/issues/{assunto}/comments", [], 1
        while lidos := pedir(f"{caminho}?per_page=100&page={pagina}"):
            comentarios, pagina = comentarios + lidos, pagina + 1
        ha = avisos(pedidos, _dt.datetime.fromisoformat(mudou), comentarios, repositorio.split("/")[0],
                    agora or _dt.datetime.now(_dt.timezone.utc))
        for motivo, texto in ha:
            pedir(caminho, {"body": f"{_marca(motivo)}\n**Aviso.** {texto}"})
            print(f"avisado: {motivo}")
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as erro:
        print(f"erro: não se conseguiu vigiar: {type(erro).__name__} {getattr(erro, 'code', '')}", file=sys.stderr)
        return 2
    print(f"{len(pedidos)} pedido(s), {len(ha)} aviso(s) novo(s)")
    return 0
