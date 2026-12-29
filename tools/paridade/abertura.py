"""O que se liga em produção para a primeira loja, por que ordem e com que condição (KAM-594).

    python -m paridade [--root .] abertura                      a lista, por ordem, e o que falta a cada função
    python -m paridade [--root .] abertura --ligar menu,stock   se essa combinação se pode ligar, e o que lhe falta

Lê a mesma `infra/paridade.yaml`. As `funcoes` dizem quando cada uma se liga (`abre`), que outras têm de estar
ligadas (`pede`) e o que falta antes (`falta`); cada diferença aponta para a sua com `funcao`. Uma função sem
diferenças e sem nada em falta já está igual nos dois lados: conta como ligada. O `antes_de_abrir` são os tickets que não ligam nada
e sem os quais não se abre.

Não liga nada, não fala com servidor nenhum e não corre nos gates: ler estes campos na CI é decisão do fundador.
Código de saída 0 = a lista (ou a combinação) é coerente, 1 = não é, 2 = não se conseguiu ler. Coerente não é
pronta: o que falta escreve-se, e não muda o código.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

from kamba_yaml import load_file

TABELA = "infra/paridade.yaml"
PRIMEIRA, DEPOIS, DECISAO = ABRE = ("primeira_loja", "depois", "decisao")
#: Não levam ticket, e tiram-se à mão. `textos`: o fundador ainda não os aprovou. `medicao`: falta em `staging`, e o
#: ticket que a deixou por fazer já não tem critérios por marcar; a `razao` da diferença diz qual é.
SEM_TICKET = {"textos": "textos por aprovar", "medicao": "medição em `staging`, sem ticket aberto"}
COM_TICKET = ("codigo", "medicao", "parecer", "chave", "terceiro", "servidor")
_FALTA = re.compile(rf"(?P<tipo>{'|'.join(COM_TICKET)}) (?P<ticket>KAM-\d{{3}})")
_TITULO = re.compile(r"^## (KAM-\d{3}) — (.+?)\s*$", re.M)
_POR_MARCAR = re.compile(r"^\s*- \[ \]", re.M)
#: O que os tickets escrevem. «Não é obrigatório antes de produção» diz o contrário.
_OBRIGATORIO = re.compile(r"(?P<nao>\bnão (?:é |está )?)?obrigatóri[oa] antes d(?:[eao]|as|os)\s+(?!`)", re.I)


@dataclasses.dataclass(frozen=True)
class Funcao:
    id: str
    nome: str
    abre: str
    pede: tuple[str, ...]
    falta: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class Ticket:
    titulo: str
    por_marcar: int
    obrigatorio: bool


@dataclasses.dataclass(frozen=True)
class Lista:
    funcoes: dict[str, Funcao]
    #: As que ainda diferem entre os dois ambientes, ou têm uma condição por cumprir: o que há para ligar.
    por_ligar: frozenset[str]
    antes: tuple[str, ...]
    fora: dict[str, str]
    tickets: dict[str, Ticket]


def ler_tickets(raiz: Path) -> dict[str, Ticket]:
    """Aberto é ter um critério por marcar: é a letra do ticket, e não a memória de quem o fechou."""
    tickets: dict[str, Ticket] = {}
    for ficheiro in sorted([*raiz.glob("specs/EPIC-*.md"), *raiz.glob("specs/tickets/KAM-*.md")]):
        texto = ficheiro.read_text(encoding="utf-8")
        titulos = list(_TITULO.finditer(texto))
        for titulo, seguinte in zip(titulos, [*titulos[1:], None], strict=False):
            corpo = texto[titulo.end(): seguinte.start() if seguinte else len(texto)]
            tickets[titulo[1]] = Ticket(
                titulo[2], len(_POR_MARCAR.findall(corpo)),
                any(not m["nao"] for m in _OBRIGATORIO.finditer(corpo)),
            )
    return tickets


def ler(raiz: Path) -> tuple[Lista, list[str]]:
    dados = load_file(raiz / TABELA)
    funcoes, defeitos = {}, []
    for f in dados["funcoes"]:
        funcao = Funcao(f["id"], f["nome"], f["abre"], tuple(f.get("pede") or ()), tuple(f.get("falta") or ()))
        if funcao.id in funcoes:
            defeitos.append(f"função `{funcao.id}` repetida")
        if funcao.abre not in ABRE:
            defeitos.append(f"função `{funcao.id}`: `abre` quer um de {ABRE}")
        funcoes[funcao.id] = funcao
    por_ligar = set()
    for numero, d in enumerate(dados["diferencas"], 1):
        funcao = d.get("funcao")
        if funcao is not None and funcao not in funcoes:
            defeitos.append(f"entrada {numero}: a função `{funcao}` não existe")
        elif funcao is not None:
            por_ligar.add(funcao)
        elif d.get("estado") == "em_falta":
            defeitos.append(f"entrada {numero} ({d['nomes'][0]}): em falta e sem `funcao`; ninguém sabe quando se liga")
    # Desligada nos dois lados não é diferença nenhuma, e está por ligar na mesma: di-lo a condição por cumprir.
    por_ligar |= {f.id for f in funcoes.values() if f.falta}
    fora = {f["ticket"]: str(f.get("razao") or "") for f in dados.get("nao_trava") or ()}
    lista = Lista(funcoes, frozenset(por_ligar), tuple(dados.get("antes_de_abrir") or ()), fora, ler_tickets(raiz))
    return lista, defeitos + _defeitos(lista)


def _defeitos(lista: Lista) -> list[str]:
    saida = []
    nomeados = {*lista.antes, *lista.fora}
    for f in lista.funcoes.values():
        for outra in f.pede:
            if outra not in lista.funcoes:
                saida.append(f"função `{f.id}`: pede `{outra}`, que não existe")
            elif f.id not in lista.por_ligar and outra in lista.por_ligar:
                saida.append(f"função `{f.id}`: está ligada em produção, e pede `{outra}`, que não está")
            elif f.abre == PRIMEIRA and lista.funcoes[outra].abre != PRIMEIRA:
                saida.append(f"função `{f.id}`: é da primeira loja, e pede `{outra}`, que não é")
        for condicao in f.falta:
            m = _FALTA.fullmatch(condicao)
            if m is None and condicao not in SEM_TICKET:
                saida.append(f"função `{f.id}`: «{condicao}» não é uma condição")
            elif m is not None:
                nomeados.add(m["ticket"])
                saida += _fechado(lista, m["ticket"], f"função `{f.id}`: «{condicao}»")
    for ticket in lista.antes:
        saida += _fechado(lista, ticket, "`antes_de_abrir`")
    for ticket, razao in lista.fora.items():
        saida += _fechado(lista, ticket, "`nao_trava`")
        if not razao.strip():
            saida.append(f"`nao_trava`: {ticket} sem `razao`")
    saida += [
        f"{ticket}: diz que é obrigatório antes de produção, está aberto, e a lista não o nomeia"
        for ticket, t in sorted(lista.tickets.items())
        if t.obrigatorio and t.por_marcar and ticket not in nomeados
    ]
    return saida


def _fechado(lista: Lista, ticket: str, onde: str) -> list[str]:
    if ticket not in lista.tickets:
        return [f"{onde}: o {ticket} não existe"]
    if not lista.tickets[ticket].por_marcar:
        return [f"{onde}: o {ticket} está fechado; tira-se daqui, ou aponta-se para quem o leva"]
    return []


def ordenar(funcoes: dict[str, Funcao], ids) -> list[str]:
    """Cada função depois das que pede, e pela ordem do ficheiro no resto."""
    ids, feitas, a_meio = set(ids), [], []

    def por(identificador: str) -> None:
        if identificador in feitas or identificador not in funcoes:
            return
        if identificador in a_meio:
            raise ValueError(f"as funções {' → '.join([*a_meio, identificador])} pedem-se em círculo")
        a_meio.append(identificador)
        for outra in funcoes[identificador].pede:
            por(outra)
        a_meio.pop()
        feitas.append(identificador)

    for identificador in funcoes:
        if identificador in ids:
            por(identificador)
    return [f for f in feitas if f in ids]


def combinar(lista: Lista, pedidas: list[str]) -> list[str]:
    """O que falta a uma combinação. O que já está ligado em produção conta."""
    ligadas = set(pedidas) | (set(lista.funcoes) - lista.por_ligar)
    saida = [f"`{f}` não é uma função da {TABELA}" for f in pedidas if f not in lista.funcoes]
    for f in ordenar(lista.funcoes, pedidas):
        saida += [f"`{f}` pede `{o}`, que não está na combinação" for o in lista.funcoes[f].pede if o not in ligadas]
    return saida


def _linha(lista: Lista, numero: int, identificador: str) -> str:
    f = lista.funcoes[identificador]
    pede = ", ".join(f"`{o}`" for o in f.pede) or "—"
    falta = "; ".join(SEM_TICKET.get(c, c) for c in f.falta) or "só a ordem do fundador"
    return f"| {numero} | `{f.id}` | {f.nome} | {pede} | {falta} |"


def escrever(lista: Lista) -> list[str]:
    """A lista em Markdown."""
    saida = ["## Antes de ligar seja o que for", "", "| Ticket | O que é | Critérios por marcar |", "|---|---|---|"]
    saida += [f"| {t} | {lista.tickets[t].titulo} | {lista.tickets[t].por_marcar} |" for t in lista.antes if t in lista.tickets]
    titulos = {
        PRIMEIRA: "O que se liga para a primeira loja, por esta ordem",
        DEPOIS: "O que pode ligar-se depois", DECISAO: "O que espera por outra decisão",
    }
    for abre, titulo in titulos.items():
        ids = ordenar(lista.funcoes, [f.id for f in lista.funcoes.values() if f.abre == abre and f.id in lista.por_ligar])
        saida += ["", f"## {titulo}", "", "| N.º | Função | O que faz | Pede | Falta |", "|---|---|---|---|---|"]
        saida += [_linha(lista, n, i) for n, i in enumerate(ids, 1)]
        if abre == PRIMEIRA:
            prontas = sum(not lista.funcoes[i].falta for i in ids)
            saida += ["", f"{prontas} de {len(ids)} só esperam pela ordem do fundador."]
    return saida


def correr(raiz: Path, ligar: str | None) -> int:
    lista, defeitos = ler(raiz)
    if ligar is not None:
        pedidas = [f.strip() for f in ligar.split(",") if f.strip()]
        if not pedidas:
            raise ValueError("`--ligar` quer pelo menos uma função")
        defeitos += combinar(lista, pedidas)
        ids = ordenar(lista.funcoes, pedidas)
        print("\n".join(["| N.º | Função | O que faz | Pede | Falta |", "|---|---|---|---|---|",
                         *(_linha(lista, n, i) for n, i in enumerate(ids, 1))]))
    else:
        print("\n".join(escrever(lista)))
    if defeitos:
        print("\n".join(["", "**A lista não é coerente:**", "", *(f"- {d}" for d in defeitos)]))
    return 1 if defeitos else 0
