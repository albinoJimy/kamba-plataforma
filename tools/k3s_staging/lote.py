"""As medicoes de um lote em `staging`, de seguida e no mesmo codigo (KAM-470).

    python -m k3s_staging --root .. lote --medicoes carrinho,stock,entregas --ambiente staging --ssh <no> --chave <chave>

Reserva `staging` uma vez (KAM-468) e corre cada medicao como se corre sozinha, noutro processo e com `--reserva`. Uma
medicao vermelha nao pára as outras. Antes de cada uma, o stock da loja de ensaio volta a ter folga (KAM-486), e
uma que confirme pagamentos so comeca se couber no que falta para o limite diario da loja (KAM-496), e uma que crie produtos
so se a loja nao estiver limitada (KAM-528); as outras seguem.
**Pára** o que torna as seguintes sem sentido: a reserva perdida, outro codigo instalado, o stock por repor, uma limpeza que
falhou, ou uma medicao de que nao se viu o fim. O que ficou por correr diz-se `não correu`, e o comando sai com erro.

O relatorio leva so o que esta em `Linha`: nada do que as medicoes imprimem passa para la, porque pode trazer ids de clientes.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from . import aplicar, limite, reposicao, reserva, reserva_cli, valores

PASSOU, FALHOU, NAO_CORREU = "passou", "falhou", "não correu"
NAO_SE_SABE = "não se sabe"
TODAS = "Todas correram."
NEM_TODAS = "Não correram todas: a nota diz porquê."


@dataclasses.dataclass
class Linha:
    medicao: str
    resultado: str = NAO_CORREU
    comecou: str = ""
    duracao_s: int = 0
    #: `sim`, `falhou`, ou `não se sabe` se a medicao nao chegou a dizer.
    limpeza: str = ""
    nota: str = ""


def limpou(saida: str) -> bool | None:
    """O que a linha `fim` do guiao diz da limpeza e da reposicao. `None` se nao ha uma, e uma so."""
    fins = []
    for linha in saida.splitlines():
        try:
            lido = json.loads(linha)
        except ValueError:
            continue
        if isinstance(lido, dict) and lido.get("passo") == "fim":
            fins.append(lido)
    if len(fins) != 1:
        return None
    limpeza = fins[0].get("limpeza")
    if not isinstance(limpeza, dict) or "reposto" not in fins[0]:
        return None
    chatwoot = limpeza.get("chatwoot") or {}
    return bool(fins[0]["reposto"]) and "erro" not in limpeza and "erro" not in chatwoot and not limpeza.get("contactos_restantes")


def correr_uma(raiz: Path, opcoes, nome: str, dono: str) -> tuple[int, str]:
    """A medicao, pelo mesmo comando com que se corre sozinha. O que ela diz ve-se a passar."""
    comando = [sys.executable, "-m", "k3s_staging", "--root", str(raiz), nome, "--ambiente", opcoes.ambiente,
               "--ssh", opcoes.ssh, "--chave", str(opcoes.chave.resolve()), "--reserva", dono]
    saida = []
    with subprocess.Popen(comando, cwd=raiz / "tools", stdout=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace") as processo:
        for linha in processo.stdout:
            saida.append(linha)
            print(linha, end="", flush=True)
    return processo.returncode, "".join(saida)


def relatorio(linhas: list[Linha], instalado: dict, fecho: str) -> str:
    texto = [
        f"Lote medido no commit `{instalado.get('commit', '')}` ({instalado.get('staging', '')}). {fecho}", "",
        "| Medição | Resultado | Começou (UTC) | Duração | Limpeza | Nota |", "|---|---|---|---|---|---|",
    ]
    for x in linhas:
        celulas = (f"`{x.medicao}`", x.resultado, x.comecou, f"{x.duracao_s} s" if x.comecou else "", x.limpeza, x.nota)
        texto.append("| " + " | ".join(c or "—" for c in celulas) + " |")
    return "\n".join(texto) + "\n"


def nomes(pedido: str, conhecidas: frozenset[str]) -> list[str]:
    lidos = [x.strip() for x in pedido.split(",") if x.strip()]
    estranhos = sorted(set(lidos) - conhecidas)
    if not lidos or estranhos or len(set(lidos)) != len(lidos):
        porque = f"nao conheco {', '.join(estranhos)}" if estranhos else "a lista esta vazia ou repete uma medicao"
        raise aplicar.Recusado(f"o lote: {porque}. Ha: {', '.join(sorted(conhecidas))}")
    return lidos


def comando(raiz: Path, opcoes, conhecidas: frozenset[str], pedir: Callable[..., dict] = reserva_cli.pedir,
            correr_uma: Callable[..., tuple[int, str]] = correr_uma, relogio: Callable[[], float] = time.monotonic,
            repor: Callable[..., list[str]] = reposicao.repor, falta: Callable[..., int] = limite.falta,
            limitada: Callable[..., bool] = limite.limitada) -> int:
    linhas = [Linha(n) for n in nomes(opcoes.medicoes, conhecidas)]
    transporte, kubectl = reserva_cli._no(opcoes)
    dono = reserva_cli.novo_id()
    tida = reserva_cli.tomar(transporte, kubectl, dono, reserva_cli._quem(raiz), f"lote de {len(linhas)}", pedir)
    if not tida["ok"]:
        raise aplicar.Recusado(f"o lote nao comecou, {tida['porque']}")
    antes = tida["instalado"]
    print(f"lote: staging reservado no commit {antes['commit'][:12]}", flush=True)
    libertar, fecho = True, ""
    try:
        for linha in linhas:
            # O prazo conta de novo para cada uma, e o que esta instalado tem de ser o do principio.
            try:
                agora = pedir(transporte, kubectl, "renovar", id=dono)
            except (aplicar.Recusado, OSError):
                agora = {"ok": False}
            if not agora["ok"] or agora["instalado"] != antes:
                fecho = "Parou: " + ("o que está instalado mudou." if agora["ok"] else "a reserva perdeu-se.")
                break
            linha.nota = (limite.porque_nao_cria(linha.medicao, lambda: limitada(raiz, opcoes))
                          or limite.porque_nao_cabe(linha.medicao, lambda: falta(raiz, opcoes)))
            if linha.nota:
                print(f"lote: {linha.medicao} nao correu: {linha.nota}", flush=True)
                continue
            try:
                subiram = repor(raiz, opcoes)
            except (aplicar.Recusado, OSError) as erro:
                print(f"lote: {erro}", file=sys.stderr, flush=True)
                fecho = f"Parou: o stock da loja de teste não ficou reposto antes de `{linha.medicao}`."
                break
            print(f"lote: stock reposto em {', '.join(subiram) or 'nenhum artigo, todos tinham folga'}", flush=True)
            linha.comecou = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            linha.resultado, linha.limpeza = FALHOU, NAO_SE_SABE
            print(f"lote: {linha.medicao}", flush=True)
            # Ate se ver o fim: uma interrupcao aqui deixa o guiao vivo no no, e a reserva nao se liberta.
            libertar, fecho = False, f"Parou: não se viu o fim de `{linha.medicao}`. `staging` fica reservado até caducar."
            inicio = relogio()
            try:
                codigo, saida = correr_uma(raiz, opcoes, linha.medicao, dono)
            finally:
                linha.duracao_s = round(relogio() - inicio)
            limpa = limpou(saida)
            linha.limpeza = {True: "sim", False: "falhou", None: NAO_SE_SABE}[limpa]
            # Sem a linha `fim`, so a recusa (2) diz que nada ficou a correr no no. Em Windows um filho morto da um codigo
            # positivo, e por isso nao chega olhar para os negativos.
            if codigo in valores.SEM_FIM_SABIDO or codigo < 0 or (limpa is None and codigo != 2):
                break
            libertar, fecho = True, ""
            if codigo == 0 and limpa:
                linha.resultado = PASSOU
            if not limpa:
                fecho = f"Parou: a limpeza de `{linha.medicao}` não se confirmou."
                break
    finally:
        if libertar:
            fecho = _devolver(pedir, transporte, kubectl, dono, antes, linhas) or fecho
        fecho = fecho or ("" if all(x.comecou or x.nota for x in linhas) else "Parou: interrompido.")
        texto = relatorio(linhas, antes, fecho or (TODAS if all(x.comecou for x in linhas) else NEM_TODAS))
        print("\n" + texto, flush=True)
        if opcoes.relatorio:
            opcoes.relatorio.write_text(texto, encoding="utf-8")
    return 0 if not fecho and all(x.resultado == PASSOU for x in linhas) else 1


def _devolver(pedir: Callable[..., dict], transporte: list[str], kubectl: list[str], dono: str, antes: dict,
              linhas: list[Linha]) -> str:
    """Liberta, e diz o que isso mostrou de errado. Se `staging` mudou, a ultima que correu nao conta."""
    try:
        fim = pedir(transporte, kubectl, "libertar", id=dono)
    except (aplicar.Recusado, OSError):
        return "Não se sabe se a reserva se manteve até ao fim."
    if fim["ok"] and fim["instalado"] == antes:
        return ""
    for linha in reversed(linhas):
        if linha.comecou:
            linha.resultado, linha.nota = FALHOU, "a reserva perdeu-se, ou o que está instalado mudou, até ao fim dela"
            break
    return "Parou: a reserva perdeu-se, ou o que está instalado mudou."


def argumentos(analisador: argparse.ArgumentParser) -> None:
    analisador.add_argument("--medicoes", required=True, help="os nomes, separados por virgulas, pela ordem em que correm")
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
    analisador.add_argument("--relatorio", type=Path, help="onde se escreve o relatorio, em Markdown, para a evidencia")
