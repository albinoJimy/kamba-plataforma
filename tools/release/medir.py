"""O *job* do cluster que mede o que se instalou em `staging`, sem o PC de ninguém (KAM-608).

    python -m release medir --referencia ghcr.io/<dono>/kamba/release --identidade <I> --repositorio <dono>/<nome>
        --assunto <número da issue> --chave-do-github <ficheiro>

Vem a seguir ao `puxar` (KAM-328), noutro espaço e com outra conta. O fundador aprovou a 2026-12-30 os dois acessos que
pede, só em `staging`: a conta `medidor`, que corre comandos dentro dos Pods e por isso, na prática, lê os segredos de lá,
e uma chave do GitHub com prazo, para comentar neste repositório.

## O que faz, por ordem

1. **O que ficou por dizer.** Um relatório que não chegou ao GitHub fica no ConfigMap `kamba-medicoes`, e publica-se antes
   de tudo o resto. Enquanto não sair não se mede mais nada: o seguinte escrevia por cima dele.
   Uma corrida que morreu a meio (`em_curso`) não se repete: diz-se que se interrompeu.
   Um Pod mandado parar (`SIGTERM`) não morre a meio: passa a ordem ao guião, espera que ele reponha a loja, e publica.
2. **O que está instalado.** O `kamba-release` tem de dizer `implantado`. Um *digest* já visto sai 0.
3. **A reserva.** Se alguém mede ou instala, sai 0 e volta-se daí a cinco minutos.
4. **A assinatura.** O *digest* vem do cluster, onde mais gente escreve: confere-se a atestação dele antes de correr uma
   linha do que traz. A árvore sai dele, como no `puxar`.
5. **O pedido.** O `infra/k3s/staging/medicoes.json` da árvore (`k3s_staging/no_servidor.py`): uma lista, de que se mede o
   primeiro que ainda não se mediu, um por corrida. Os nomes já medidos ficam em `medidos`, e não se repetem.
6. **O lote** do KAM-470, da árvore da release, com `--ssh aqui`. É ele que toma a reserva, repõe o stock e escreve o
   relatório. Se se recusou antes de começar, tenta-se outra vez, até `TENTATIVAS`.
7. **O relatório**, num comentário. O repositório é público: só sai o que o `lote.relatorio` escreve, e o que as medições
   imprimem fica no registo do Pod.

Nada se lê do GitHub: um comentário de fora não chega aqui.

## Códigos de saída

0 = nada a fazer, ou tudo passou e está publicado; 1 = recusado, ou uma medição que não passou; 2 = erro, ou um relatório
por publicar.
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import http.client
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from k3s_staging import reserva
from k3s_staging.no_servidor import PEDIDO

from . import puxar
from .puxar import AMBIENTE, CONTEXTO, ESPACO, Recusado

#: O ConfigMap com o que se mediu por último. Cria-o o operador, com o `medir.yaml`.
REGISTO = "kamba-medicoes"
GESTOR = "kamba-medir"
EM_CURSO, ACABOU, INTERROMPIDA = "em_curso", "acabou", "interrompida"
#: *Proposta*: um lote que se recusa três vezes antes de começar não se recusa por azar.
TENTATIVAS = 3
#: *Proposta*: as 6 h do `medir.yaml`, menos 20 min para extrair a árvore e publicar.
PRAZO_S = 20400
#: *Proposta*: quanto se espera entre as tentativas de guardar um relatório que levou horas a fazer.
ESPERAS_AO_GUARDAR = (0, 5, 15, 30, 60)
#: Os nomes já medidos que se guardam. *Proposta*: mais do que os que o ficheiro alguma vez terá.
MEDIDOS = 200
API_DO_GITHUB = "https://api.github.com"

#: O `lote` da árvore, à parte para o ensaio o trocar: (código, relatório ou "").
Medir = Callable[[Path, str, list[str], Path], tuple[int, str]]


#: O princípio de cada relatório e a data da chave. O `vigia` procura-os nos comentários.
TITULO = "**Medições do pedido `{pedido}`**"
LINHA_DA_CHAVE = "A chave que escreve estes relatórios caduca a {dia}."


def comentar(repositorio: str, assunto: int, chave: Path, texto: str) -> None:
    """Um comentário na *issue*, com o dia em que a chave caduca, que o GitHub diz em cada resposta. `OSError` se não ficou. A chave lê-se aqui, e não passa ao que mede."""
    valor = chave.read_text(encoding="utf-8").strip()
    # Uma quebra de linha a meio fazia o `http.client` levantar um erro com a chave inteira na mensagem.
    if not re.fullmatch(r"[\x21-\x7e]+", valor):
        raise OSError("a chave do GitHub está vazia, ou tem mais do que uma palavra")
    issue = f"{API_DO_GITHUB}/repos/{repositorio}/issues/{assunto}"
    cabecalhos = {"Authorization": f"Bearer {valor}", "Accept": "application/vnd.github+json",
                  "Content-Type": "application/json", "User-Agent": "kamba-medir", "X-GitHub-Api-Version": "2022-11-28"}
    with urllib.request.urlopen(urllib.request.Request(issue, headers=cabecalhos), timeout=30) as resposta:  # noqa: S310
        dia = re.match(r"\d{4}-\d{2}-\d{2}", resposta.headers.get("github-authentication-token-expiration", ""))
    texto += "\n" + (LINHA_DA_CHAVE.format(dia=dia[0]) if dia else "O GitHub não disse quando caduca a chave que escreve estes relatórios.")
    pedido = urllib.request.Request(f"{issue}/comments", method="POST", headers=cabecalhos,
                                    data=json.dumps({"body": texto}).encode("utf-8"))
    with urllib.request.urlopen(pedido, timeout=30) as resposta:  # noqa: S310 — o URL começa pela constante acima
        if resposta.status != 201:
            raise OSError(f"o GitHub respondeu {resposta.status}")


def medir_o_lote(arvore: Path, configuracao: str, medicoes: list[str], pasta: Path) -> tuple[int, str]:
    """O `lote` da árvore, neste Pod. Os guiões chamam `k3s kubectl`, como no nó: aqui é um atalho para o `kubectl`."""
    atalhos = pasta / "bin"
    atalhos.mkdir()
    k3s = atalhos / "k3s"
    k3s.write_text(f'#!/bin/sh\nshift\nexec kubectl --kubeconfig "{configuracao}" --context "{CONTEXTO}" "$@"\n', encoding="utf-8")
    k3s.chmod(0o755)
    relatorio = pasta / "relatorio.md"
    ambiente = {**os.environ, "PYTHONPATH": str(arvore / "tools"), "PATH": f"{atalhos}{os.pathsep}{os.environ.get('PATH', '')}"}
    processo = subprocess.Popen(
        [sys.executable, "-m", "k3s_staging", "--root", str(arvore), "lote", "--medicoes", ",".join(medicoes),
         "--ambiente", AMBIENTE, "--ssh", "aqui", "--chave", os.devnull, "--prazo", str(PRAZO_S), "--relatorio", str(relatorio)],
        cwd=arvore / "tools", env=ambiente, start_new_session=True,
    )

    def passar(*_: object) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(processo.pid, signal.SIGTERM)

    # Ao grupo inteiro: o guião repõe a loja, e o lote e o comando dele esperam (`valores.esperar_pelo_guiao`). Depois disto
    # falta só publicar, e uma ordem para parar já não muda nada.
    signal.signal(signal.SIGTERM, passar)
    codigo = processo.wait()
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    return codigo, relatorio.read_text(encoding="utf-8") if relatorio.exists() else ""


def ler_o_pedido(arvore: Path) -> tuple[list[dict], str]:
    """(os pedidos, porque não serve), lido pelo código da árvore: é ela que sabe que medições tem."""
    feito = subprocess.run([sys.executable, "-m", "k3s_staging", "--root", str(arvore), "pedido"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=arvore / "tools",
                           env={**os.environ, "PYTHONPATH": str(arvore / "tools")})
    if feito.returncode == 0:
        try:
            return [{"pedido": x["pedido"], "medicoes": x["medicoes"]} for x in json.loads(feito.stdout)], ""
        except (ValueError, KeyError, TypeError):
            pass
    # Vai para um comentário público: só sai a recusa do próprio ficheiro.
    ultima = (feito.stderr.strip().splitlines() or [""])[-1]
    return [], ultima[ultima.index(str(PEDIDO)):][:300] if str(PEDIDO) in ultima else "o porquê está no registo do Pod"


def medir(
    opcoes,
    correr: puxar.Correr = puxar.correr,
    extrair: Callable[[str, Path], Path] = puxar.extrair,
    ler_o_pedido: Callable[[Path], tuple[list[dict], str]] = ler_o_pedido,
    medir_o_lote: Medir = medir_o_lote,
    comentar: Callable[[str, int, Path, str], None] = comentar,
    agora: Callable[[], _dt.datetime] = puxar._agora,
    conta: Path = puxar.CONTA,
) -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="medir-") as temporaria:
            return _Volta(opcoes, Path(temporaria), correr, comentar, agora, conta).correr(extrair, ler_o_pedido, medir_o_lote)
    except Recusado as erro:
        print(f"RECUSADO: {erro}")
        return 1
    except (OSError, tarfile.TarError) as erro:
        print(f"erro: {type(erro).__name__}: {erro}", file=sys.stderr)
        return 2


class _Volta:
    def __init__(self, opcoes, pasta: Path, correr: puxar.Correr, comentar, agora, conta: Path) -> None:
        self.opcoes, self.pasta, self.comando, self.comentar, self.agora = opcoes, pasta, correr, comentar, agora
        self.configuracao = puxar.kubeconfig(pasta, conta)

    def kubectl(self, *args: str, entrada: str | None = None) -> subprocess.CompletedProcess:
        return self.comando(["kubectl", "--kubeconfig", str(self.configuracao), "--context", CONTEXTO, "-n", ESPACO, *args],
                            entrada=entrada)

    def ler(self, nome: str) -> dict:
        return reserva._ler(self.kubectl, nome)[0]

    def gravar(self, dados: dict[str, str]) -> dict[str, str]:
        """O `data` inteiro: uma chave que falte sai do objecto."""
        dados = {**dados, "hora": puxar._hora(self.agora())}
        feito = self.kubectl("apply", "--server-side", "--force-conflicts", "--field-manager", GESTOR, "-f", "-",
                             entrada=json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                                                 "metadata": {"name": REGISTO, "namespace": ESPACO}, "data": dados}))
        if feito.returncode != 0:
            raise OSError(f"{ESPACO}/{REGISTO} não se gravou ({feito.returncode})")
        return dados

    def publicar(self, registo: dict[str, str]) -> bool:
        """Guarda antes de publicar: o que não chegar ao GitHub sai na volta seguinte. Se o cluster não guardar, publica-se
        na mesma, porque o relatório não está em mais lado nenhum."""
        guardado = self.guardar({**registo, "publicado": "nao"})
        titulo = f"{TITULO.format(pedido=registo.get('pedido', ''))}, no commit `{registo.get('commit', '')[:12]}`"
        try:
            self.comentar(self.opcoes.repositorio, self.opcoes.assunto, Path(self.opcoes.chave_do_github),
                          f"{titulo}\n\n{registo['relatorio']}")
        except (OSError, ValueError, http.client.HTTPException) as erro:
            # O nome da excepção e o código chegam: a mensagem de um erro de rede pode trazer o pedido.
            print(f"erro: o relatório não chegou ao GitHub ({type(erro).__name__} {getattr(erro, 'code', '')}); "
                  + (f"fica em {ESPACO}/{REGISTO}" if guardado else "nem ficou guardado: está só neste registo"), file=sys.stderr)
            return False
        return self.guardar({**registo, "publicado": "sim"})

    def guardar(self, registo: dict[str, str]) -> bool:
        for espera in ESPERAS_AO_GUARDAR:
            time.sleep(espera)
            with contextlib.suppress(OSError):
                self.gravar(registo)
                return True
        return False

    def correr(self, extrair, ler_o_pedido, medir_o_lote: Medir) -> int:
        registo = self.ler(REGISTO)
        if registo.get("estado") == EM_CURSO:
            registo = self.gravar({**registo, "estado": INTERROMPIDA, "publicado": "nao", "relatorio": (
                "Não se sabe como acabou: o Pod morreu a meio, ou o resultado não ficou guardado. Se este pedido já tiver um relatório "
                "acima, vale esse. Não se repete sozinho.")})
        if registo.get("publicado") == "nao":
            return 1 if self.publicar(registo) else 2

        release = self.ler(puxar.REGISTO)
        digest = release.get("digest", "")
        if release.get("staging") != "implantado" or not digest or digest == registo.get("digest"):
            print(f"nada a fazer: staging {release.get('staging') or 'por instalar'}, {digest or 'sem digest'}")
            return 0
        tida = reserva.ler(self.kubectl)
        if reserva.activa(tida, self.agora()):
            print(f"staging está reservado: {reserva.descrever(tida)}. Tenta-se na corrida seguinte")
            return 0

        commit = self.conferir(digest, release.get("commit", ""))
        arvore = extrair(f"{self.opcoes.referencia}@{digest}", self.pasta / "arvore")
        pedidos, porque = ler_o_pedido(arvore)
        medidos = registo.get("medidos", "").split()
        if porque:
            novo = {"pedido": "ilegível", "medidos": " ".join(medidos), "digest": digest, "commit": commit, "estado": ACABOU, "relatorio": f"Não se mediu: {porque}"}
            return 1 if self.publicar(novo) else 2
        por_medir = [x for x in pedidos if x["pedido"] not in medidos]
        if not por_medir:
            print("nada a medir neste commit")
            self.gravar({**registo, "digest": digest})
            return 0

        pedido, medicoes = por_medir[0]["pedido"], por_medir[0]["medicoes"]
        tentativa = int(registo["tentativas"]) + 1 if registo.get("por_medir") == pedido else 1
        # O *digest* só fica visto com o último pedido dele: até lá a corrida seguinte volta a lê-lo.
        novo = {"pedido": pedido, "medidos": " ".join([*medidos, pedido][-MEDIDOS:]), "commit": commit,
                "digest": digest if len(por_medir) == 1 else ""}
        self.gravar({**novo, "estado": EM_CURSO})
        print(f"a medir {pedido}: {', '.join(medicoes)}", flush=True)
        codigo, relatorio = medir_o_lote(arvore, str(self.configuracao), medicoes, self.pasta)
        if not relatorio and codigo == 2 and tentativa < TENTATIVAS:
            # O lote recusou-se antes de tocar em alguma coisa: o registo volta ao que era, e conta-se.
            antes = {k: v for k, v in registo.items() if k not in ("por_medir", "tentativas")}
            self.gravar({**antes, "por_medir": pedido, "tentativas": str(tentativa)})
            print(f"o lote não começou ({tentativa} de {TENTATIVAS}): tenta-se na corrida seguinte")
            return 1
        relatorio = relatorio or f"Não há relatório: o lote saiu com {codigo}. O porquê está no registo do Pod."
        if not self.publicar({**novo, "estado": ACABOU, "relatorio": relatorio}):
            return 2
        return 0 if codigo == 0 else 1

    def conferir(self, digest: str, commit: str) -> str:
        """O commit que a atestação deste *digest* diz, se for a do *workflow* de `main`, e a mesma que se instalou."""
        referencia = f"{self.opcoes.referencia}@{digest}"
        atestacao = self.comando([
            "cosign", "verify-attestation", "--type", puxar.TIPO,
            "--certificate-identity", self.opcoes.identidade, "--certificate-oidc-issuer", self.opcoes.emissor, referencia,
        ])
        if atestacao.returncode == 127:
            raise OSError("cosign ausente")
        if atestacao.returncode != 0:
            raise Recusado(f"a atestação de {referencia} não se verifica")
        atestado, predicado = puxar.da_atestacao(atestacao.stdout)
        if atestado != digest:
            raise Recusado(f"a atestação é de {atestado}, e não de {digest}")
        lido = puxar.ler_release(digest, predicado, self.pasta).commit
        if lido != commit:
            raise Recusado(f"a release é do commit {lido[:12]}, e o cluster diz {commit[:12]}")
        return lido
