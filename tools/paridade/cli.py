"""O que corre em `staging` corre em produção, ou está escrito porque não (KAM-428).

    python -m paridade [--root .] check [--aviso]   as diferenças que a tabela não explica
    python -m paridade [--root .] tabela            tudo o que `staging` tem, e se produção tem
    python -m paridade [--root .] abertura [--ligar x,y]   o que se liga para a primeira loja (KAM-594, `abertura.py`)

A tabela é o `infra/paridade.yaml`, e é a mesma que se lê e que o ensaio lê. Só tem as
diferenças: o que lá não está é igual nos dois lados. O `check` falha nos dois sentidos,
com uma diferença sem linha e com uma linha que já não é diferença: uma tabela que só
cresce deixa de dizer o que falta.

Código de saída 0 = conforme, 1 = achados, 2 = não se conseguiu ler. Com `--aviso`, 0:
passá-lo a bloqueante é decisão do fundador.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from pathlib import Path

from kamba_yaml import YamlSubsetError, load_file

from . import abertura, descricao

TABELA = "infra/paridade.yaml"
ESTADOS = ("aceite", "em_falta")
SO_STAGING, SO_PROD, OUTRO_VALOR = "só em staging", "só em produção", "valor diferente"
DIFERENCAS = (SO_STAGING, SO_PROD, OUTRO_VALOR)
_TICKET = re.compile(r"KAM-\d{3}")


@dataclasses.dataclass(frozen=True)
class Diferenca:
    eixo: str
    nome: str
    o_que: str
    valores: tuple[str, str] | None = None


@dataclasses.dataclass(frozen=True)
class Linha:
    estado: str
    razao: str
    credor: str
    o_que: str
    valores: tuple[str, str] | None


def diferencas(raiz: Path) -> list[Diferenca]:
    staging, prod = descricao.staging(raiz).eixos, descricao.producao(raiz).eixos
    saida = []
    for eixo in descricao.EIXOS:
        s, p = staging[eixo], prod[eixo]
        for nome in sorted(set(s) | set(p)):
            if nome not in p:
                # As variáveis de um serviço que falta vão com ele: a linha é a do serviço.
                if eixo == "variavel" and nome.split(":")[0] not in prod["servico"]:
                    continue
                o_que, valores = SO_STAGING, None
            elif nome not in s:
                if eixo == "variavel" and nome.split(":")[0] not in staging["servico"]:
                    continue
                o_que, valores = SO_PROD, None
            elif s[nome] != p[nome]:
                # O valor não se imprime: diz-se que difere, e lê-se no compose.
                o_que, valores = OUTRO_VALOR, (s[nome], p[nome])
            else:
                continue
            saida.append(Diferenca(eixo, nome, o_que, valores))
    return saida


def ler_tabela(raiz: Path) -> tuple[dict[tuple[str, str], Linha], list[str]]:
    """As linhas por `(eixo, nome)`, e os defeitos da própria tabela."""
    linhas: dict[tuple[str, str], Linha] = {}
    defeitos = []
    for numero, entrada in enumerate(load_file(raiz / TABELA)["diferencas"], 1):
        eixo, estado = entrada.get("eixo"), entrada.get("estado")
        razao, credor = str(entrada.get("razao") or ""), str(entrada.get("credor") or "")
        onde = f"{TABELA}, entrada {numero}"
        if eixo not in descricao.EIXOS or estado not in ESTADOS or not entrada.get("nomes"):
            defeitos.append(f"{onde}: quer `eixo` de {descricao.EIXOS}, `estado` de {ESTADOS} e `nomes`")
            continue
        if not razao.strip():
            defeitos.append(f"{onde}: sem `razao`")
        if estado == "em_falta" and not credor.strip():
            defeitos.append(f"{onde}: em falta e sem `credor`")
        o_que = entrada.get("difere")
        valores = (str(entrada.get("staging")), str(entrada.get("producao"))) if o_que == OUTRO_VALOR else None
        if o_que not in DIFERENCAS or (valores and "None" in valores):
            defeitos.append(f"{onde}: quer `difere` de {DIFERENCAS}, e `staging` e `producao` se for o valor")
            continue
        for nome in entrada["nomes"]:
            if (eixo, nome) in linhas:
                defeitos.append(f"{onde}: {eixo} `{nome}` repetido")
            linhas[eixo, nome] = Linha(estado, " ".join(razao.split()), credor, o_que, valores)
    return linhas, defeitos


def achados(raiz: Path) -> tuple[list[str], dict[str, int]]:
    reais = {(d.eixo, d.nome): d for d in diferencas(raiz)}
    linhas, saida = ler_tabela(raiz)
    for chave, d in reais.items():
        if chave not in linhas:
            saida.append(f"{d.eixo} `{d.nome}`: {d.o_que}, e a {TABELA} não o explica")
        elif (linhas[chave].o_que, linhas[chave].valores) != (d.o_que, d.valores):
            # A linha explica a diferença que descreve, e não qualquer outra com o mesmo nome.
            saida.append(f"{d.eixo} `{d.nome}`: {d.o_que}, e a {TABELA} explica outra diferença")
    for eixo, nome in linhas:
        if (eixo, nome) not in reais:
            saida.append(f"{eixo} `{nome}`: está na {TABELA} e já não é diferença; tira-se a linha")
    for nome, razao in descricao.por_agendar(raiz).items():
        if not _TICKET.search(razao):
            saida.append(f"job `{nome}`: por agendar, e a razão em {descricao.JOBS_STAGING} não nomeia o ticket")
    contas = {e: sum(linhas[c].estado == e for c in reais if c in linhas) for e in ESTADOS}
    return saida, contas


def tabela(raiz: Path) -> list[str]:
    """Tudo o que `staging` tem, em Markdown, com o que produção tem e porquê."""
    reais = {(d.eixo, d.nome): d for d in diferencas(raiz)}
    linhas, _ = ler_tabela(raiz)
    staging = descricao.staging(raiz).eixos
    saida = ["| Eixo | Nome | Produção | Razão | Credor |", "|---|---|---|---|---|"]
    for eixo in descricao.EIXOS:
        for nome in sorted(set(staging[eixo]) | {n for e, n in reais if e == eixo}):
            d, linha = reais.get((eixo, nome)), linhas.get((eixo, nome))
            if d is None:
                servico = nome.split(":")[0]
                falta = eixo == "variavel" and ("servico", servico) in reais
                estado = f"não: falta o serviço `{servico}`" if falta else "igual"
                saida.append(f"| {eixo} | `{nome}` | {estado} | | |")
            elif linha is None:
                saida.append(f"| {eixo} | `{nome}` | **{d.o_que}, por explicar** | | |")
            else:
                saida.append(f"| {eixo} | `{nome}` | {linha.estado}: {d.o_que} | {linha.razao} | {linha.credor} |")
    for nome, razao in sorted(descricao.por_agendar(raiz).items()):
        saida.append(f"| job | `{nome}` | não corre em nenhum dos dois | {razao} | {', '.join(_TICKET.findall(razao))} |")
    return saida


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="paridade", description=__doc__.splitlines()[0])
    analisador.add_argument("--root", type=Path, default=Path("."))
    comandos = analisador.add_subparsers(dest="comando", required=True)
    comandos.add_parser("check").add_argument("--aviso", action="store_true", help="imprime e sai 0")
    comandos.add_parser("tabela")
    comandos.add_parser("abertura").add_argument("--ligar", metavar="ID,ID", help="confere só esta combinação")
    opcoes = analisador.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a consola do Windows é cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raiz = opcoes.root.resolve()
    aviso = getattr(opcoes, "aviso", False)
    try:
        if opcoes.comando == "tabela":
            print("\n".join(tabela(raiz)))
            return 0
        if opcoes.comando == "abertura":
            return abertura.correr(raiz, opcoes.ligar)
        lista, contas = achados(raiz)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError, YamlSubsetError) as erro:
        print(f"paridade: não se conseguiu ler: {erro}")
        return 0 if aviso else 2
    for linha in lista:
        print(f"  - {linha}")
    print(
        f"paridade: {contas['aceite']} diferença(s) aceite(s), {contas['em_falta']} em falta num dos lados, "
        f"{len(lista)} por explicar{' — AVISO, não bloqueia' if aviso and lista else ''}"
    )
    return 0 if aviso or not lista else 1


if __name__ == "__main__":
    sys.exit(main())
