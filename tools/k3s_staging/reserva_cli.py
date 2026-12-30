"""`python -m k3s_staging --root .. reserva (ver | tomar | renovar | libertar | urgente)`, e a reserva de cada medicao (KAM-468).

O pedido corre no no, com o texto do `reserva.py`. Uma medicao corrida pelo `cli.py` reserva `staging` antes de comecar e
liberta no fim, tambem quando falha; se no fim a reserva ja nao era dela, ou as imagens mudaram, sai com erro: mediu com o
codigo a mudar. Com `--reserva <id>` mede dentro de uma que ja se tem, renova-a, e nao a liberta.

**Quando nao liberta:** se o `ssh` caiu, passou do tempo ou foi interrompido. O guiao pode continuar vivo no no, a mexer no
que mede, e libertar deixava instalar por cima dele. Fica reservado ate caducar.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from . import aplicar, reserva, valores

#: Os comandos que falam com o no e nao pedem reserva: dois nao medem, a `instalacao` mede uma instalacao a decorrer. O
#: `valores-de-prod` fala com o no de producao, onde nao se mede (KAM-574).
SEM_RESERVA = frozenset({"aplicar", "segredos", "atendimento", "instalacao", "reserva", "lote", "valores-de-prod"})
#: O separador da resposta: o `ssh` pode trazer outras linhas.
MARCA = "kamba-reserva:"


def pede_reserva(opcoes) -> bool:
    """Uma medicao nova reserva sem ninguem se lembrar: so ficam de fora os nomes da lista."""
    return hasattr(opcoes, "ssh") and opcoes.comando not in SEM_RESERVA


def pedir(transporte: list[str], kubectl: list[str], accao: str, correr=subprocess.run, **dados) -> dict:
    """Um pedido ao no. `Recusado` se nao respondeu: sem saber de quem e `staging`, nao se mede."""
    fonte = Path(reserva.__file__).read_text(encoding="utf-8")
    espec = json.dumps({"kubectl": kubectl, "accao": accao, **{c: v for c, v in dados.items() if v is not None}})
    guiao = f"{fonte}\nprint({MARCA!r} + json.dumps(no_no(json.loads({espec!r}))))\n"
    try:
        feito = correr(transporte, input=guiao, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        raise aplicar.Recusado("a reserva: o no nao respondeu a tempo") from None
    respostas = [x.removeprefix(MARCA) for x in feito.stdout.splitlines() if x.startswith(MARCA)]
    if feito.returncode != 0 or len(respostas) != 1:
        erros = [x for x in feito.stderr.splitlines() if x.strip() and "post-quantum" not in x]
        raise aplicar.Recusado("a reserva nao se conseguiu: " + (aplicar.redigir(erros[-1])[:300] if erros else "sem resposta"))
    return json.loads(respostas[0])


def _no(opcoes) -> tuple[list[str], list[str]]:
    aplicar.exigir_staging(opcoes.ambiente, {})
    return valores.transporte_ssh(opcoes.ssh, opcoes.chave), ["k3s", "kubectl"]


def _quem(raiz: Path) -> str:
    """O ramo de quem mede: diz de que trabalho e a reserva, sem nome de ninguem."""
    try:
        lido = subprocess.run(["git", "-C", str(raiz), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
    except FileNotFoundError:
        # A imagem do *job* nao tem o `git` (KAM-608).
        return "o servidor"
    return lido.stdout.strip() or "sem ramo"


def novo_id() -> str:
    return secrets.token_hex(8)


def tomar(transporte: list[str], kubectl: list[str], dono: str, quem: str, motivo: str, pedir: Callable[..., dict]) -> dict:
    """Reserva com o id de quem pede. Se a resposta se perder, o no pode ter reservado: devolve-se pelo mesmo id."""
    try:
        return pedir(transporte, kubectl, "tomar", quem=quem, motivo=motivo, id=dono)
    except (aplicar.Recusado, OSError):
        try:
            pedir(transporte, kubectl, "libertar", id=dono)
        except (aplicar.Recusado, OSError):
            print("k3s_staging: nao se sabe se ficou reservado; se ficou, caduca sozinho", file=sys.stderr)
        raise


def durante(raiz: Path, opcoes, medir: Callable[[], int], pedir: Callable[..., dict] = pedir) -> int:
    """`medir()` com `staging` reservado. 2 se nao se reservou; nunca 0 se a reserva se perdeu a meio."""
    herdada = getattr(opcoes, "reserva", None)
    dono = herdada or novo_id()
    try:
        transporte, kubectl = _no(opcoes)
        if herdada:
            tida = pedir(transporte, kubectl, "renovar", id=dono)
        else:
            tida = tomar(transporte, kubectl, dono, _quem(raiz), opcoes.comando, pedir)
    except (aplicar.Recusado, OSError) as erro:
        print(f"k3s_staging: {erro}", file=sys.stderr)
        return 2
    if not tida["ok"]:
        print(f"k3s_staging: a medicao nao comecou, {tida['porque']}", file=sys.stderr)
        return 2
    antes = tida["instalado"]
    print(f"reserva: staging e desta medicao ate {tida['ate']}, no commit {antes['commit'][:12]} ({antes['staging']})", flush=True)
    try:
        codigo = medir()
    except BaseException:
        print(f"k3s_staging: interrompida; staging fica reservado ate {tida['ate']} (id {dono}), porque o guiao pode "
              "continuar no no", file=sys.stderr)
        raise
    if codigo in valores.SEM_FIM_SABIDO:
        print(f"k3s_staging: nao se viu o fim da medicao; staging fica reservado ate {tida['ate']} (id {dono})", file=sys.stderr)
        return codigo
    try:
        fim = pedir(transporte, kubectl, "conferir" if herdada else "libertar", id=dono)
    except (aplicar.Recusado, OSError) as erro:
        print(f"k3s_staging: nao se sabe se a reserva se manteve ({erro}); caduca sozinha", file=sys.stderr)
        return codigo or 1
    if not fim["ok"] or fim["instalado"] != antes:
        print("k3s_staging: a reserva perdeu-se a meio, ou o que esta instalado mudou: a medicao nao conta", file=sys.stderr)
        return codigo or 1
    print("reserva: mantida" if herdada else "reserva: libertada")
    return codigo


def argumentos(analisador) -> None:
    analisador.add_argument("accao", choices=("ver", "tomar", "renovar", "libertar", "urgente"))
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
    analisador.add_argument("--quem", help="tomar e urgente: quem pede, sem dados pessoais")
    analisador.add_argument("--motivo", help="tomar e urgente: para que")
    analisador.add_argument("--commit", help="urgente: o commit da correccao, na main; o puxar so gasta a reserva nele")
    analisador.add_argument("--minutos", type=int, help="tomar e renovar: o prazo a contar de agora")
    analisador.add_argument("--id", help="renovar e libertar: o que o tomar devolveu")


def comando(raiz: Path, opcoes, pedir: Callable[..., dict] = pedir) -> int:
    precisa = {"tomar": ("quem", "motivo"), "urgente": ("quem", "motivo", "commit"), "renovar": ("id",), "libertar": ("id",)}
    faltam = [c for c in precisa.get(opcoes.accao, ()) if not getattr(opcoes, c)]
    if faltam:
        raise aplicar.Recusado(f"a reserva: falta --{' e --'.join(faltam)}")
    if opcoes.accao == "urgente" and not re.fullmatch(r"[0-9a-f]{12,40}", opcoes.commit):
        raise aplicar.Recusado("a reserva: --commit sao 12 a 40 hexadecimais")
    if opcoes.minutos is not None and not 0 < opcoes.minutos <= reserva.MAXIMOS[reserva.MEDICAO]:
        raise aplicar.Recusado(f"a reserva: --minutos vai de 1 a {reserva.MAXIMOS[reserva.MEDICAO]}")
    transporte, kubectl = _no(opcoes)
    dito = pedir(transporte, kubectl, opcoes.accao, quem=opcoes.quem, motivo=opcoes.motivo, minutos=opcoes.minutos,
                 id=opcoes.id, commit=opcoes.commit)
    print(json.dumps(dito, ensure_ascii=False, indent=2))
    return 0 if dito["ok"] else 1
