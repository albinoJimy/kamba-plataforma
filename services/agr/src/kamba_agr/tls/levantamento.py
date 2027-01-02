"""O ponto de levantamento da loja, dito ao cliente (KAM-397).

O COM le os pontos, escolhe ou recusa, e devolve os dados crus (`levantamento` do
`propose-cart` e do `create-order`). Aqui passam a **linhas inteiras**, cada uma um *fact*
`store_line`: uma morada e um horario tem digitos, e a regra do ADR-007 e que um numero so sai
por um *fact*. O *renderer* escreve a linha tal e qual, e a camada 2 so aceita a que for igual.

As horas sao as da loja, na hora de Luanda, como a `platform.pickup_points` as guarda. **Um dia
marcado vale mais do que o dia da semana** (KAM-474): quem diz horas passa pelo `_marcados`.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from ..validador.render import LUANDA, MAXIMO_DA_DESCRICAO, _titulo_de_linha, datahora_display
from .erros import Fact

#: Porque e que o COM nao deu um ponto. Lista **fechada**: a do `levantamento/escolha.ts`.
PONTO_EM_FALTA: Final = "ponto_em_falta"
PONTO_INDISPONIVEL: Final = "ponto_indisponivel"
#: KAM-391. O pedido, ou todos, nao tem o carrinho inteiro. Os `pontos` sao os que o tem.
PONTO_SEM_STOCK: Final = "ponto_sem_stock"
LOJA_SEM_PONTOS: Final = "loja_sem_pontos"
PRAZO: Final = "prazo"
MOTIVOS: Final = (PONTO_EM_FALTA, PONTO_INDISPONIVEL, PONTO_SEM_STOCK, LOJA_SEM_PONTOS, PRAZO)

MESES: Final = (
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
)
#: Ate quantos dias a frente de hoje se diz um dia marcado (*proposta*).
DIAS_A_FRENTE: Final = 7
DIAS: Final = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
#: O rotulo da linha do contacto. E por ele que o `guard_out` sabe que numero e o da loja.
ROTULO_DO_CONTACTO: Final = "Contacto da loja"
_DIA_INTEIRO: Final = "00:00-24:00"
_UUID: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def ponto_valido(identificador: str) -> bool:
    """Se o que veio num id `ponto:` tem a forma de um ponto nosso."""
    return _UUID.fullmatch(identificador) is not None


def _horas(dia: str, entre: str) -> str:
    """`08:00-12:30,14:00-18:00` -> «08h00 às 12h30 e 14h00 às 18h00» com `entre=" às "`."""
    return " e ".join(i.replace(":", "h").replace("-", entre) for i in dia.split(","))


def horario_da_semana(horario: Sequence[str]) -> str:
    """Os sete dias numa frase, com os iguais seguidos juntos."""
    grupos: list[tuple[int, int, str]] = []
    for i, dia in enumerate(horario):
        if grupos and grupos[-1][2] == dia:
            grupos[-1] = (grupos[-1][0], i, dia)
        else:
            grupos.append((i, i, dia))
    ditos = []
    for primeiro, ultimo, dia in grupos:
        if ultimo - primeiro == 6:
            quando = "todos os dias"
        elif ultimo == primeiro:
            quando = DIAS[primeiro]
        else:
            quando = f"{DIAS[primeiro]} {'e' if ultimo == primeiro + 1 else 'a'} {DIAS[ultimo]}"
        if not dia:
            ditos.append(f"{quando} fechado")
        elif dia == _DIA_INTEIRO:
            ditos.append(f"{quando} a qualquer hora")
        else:
            ditos.append(f"{quando} das {_horas(dia, ' às ')}")
    return "; ".join(ditos)


def _marcados(ponto: Mapping[str, Any]) -> list[tuple[datetime.date, datetime.date, str]]:
    """Os `AAAA-MM-DD/AAAA-MM-DD=horas` do ponto, por ordem. Horas vazias: fechado.

    Um COM anterior ao KAM-474 nao manda o campo.
    """
    data = datetime.date.fromisoformat
    return [(data(p[:10]), data(p[11:21]), p[22:]) for p in ponto.get("diasMarcados") or ()]


def dias_diferentes(ponto: Mapping[str, Any], agora: datetime.datetime) -> str | None:
    """«Fechado a 25 de Dezembro», com os dias marcados de hoje aos sete seguintes, ou `None`."""
    hoje = agora.astimezone(LUANDA).date()
    ate_onde = hoje + datetime.timedelta(days=DIAS_A_FRENTE)
    juntos: list[tuple[datetime.date, datetime.date, str]] = []
    for de, ate, horas in _marcados(ponto):
        if juntos and juntos[-1][2] == horas and juntos[-1][1] + datetime.timedelta(days=1) == de:
            juntos[-1] = (juntos[-1][0], ate, horas)
        else:
            juntos.append((de, ate, horas))
    ditos = []
    for de, ate, horas in juntos:
        if ate < hoje or de > ate_onde:
            continue
        fim = f"{ate.day} de {MESES[ate.month - 1]}"
        if de == ate:
            quando = f"a {fim}"
        elif de < hoje:
            quando = f"até {fim}"
        elif (de.year, de.month) == (ate.year, ate.month):
            quando = f"de {de.day} a {fim}"
        else:
            quando = f"de {de.day} de {MESES[de.month - 1]} a {fim}"
        if not horas:
            ditos.append(f"fechado {quando}")
        elif horas == _DIA_INTEIRO:
            ditos.append(f"{quando} a qualquer hora")
        else:
            ditos.append(f"{quando} das {_horas(horas, ' às ')}")
    dito = "; ".join(ditos)
    return dito[:1].upper() + dito[1:] or None


def horario_de_hoje(ponto: Mapping[str, Any], agora: datetime.datetime) -> str:
    hoje = agora.astimezone(LUANDA).date()
    marcado = (horas for de, ate, horas in _marcados(ponto) if de <= hoje <= ate)
    dia = next(marcado, ponto["horario"][hoje.weekday()])
    if not dia:
        return "hoje fechado"
    return "hoje a qualquer hora" if dia == _DIA_INTEIRO else f"hoje {_horas(dia, '-')}"


def _intervalos(ponto: Mapping[str, Any], dia: datetime.date) -> list[tuple[str, str]]:
    """Os `(abre, fecha)` de um dia, em `HH:MM`. O dia marcado vale mais do que o da semana."""
    marcado = (horas for de, ate, horas in _marcados(ponto) if de <= dia <= ate)
    horas = next(marcado, ponto["horario"][dia.weekday()])
    return [(i[:5], i[6:]) for i in horas.split(",")] if horas else []


def aberto_agora(ponto: Mapping[str, Any], agora: datetime.datetime) -> str:
    """«Agora está aberto, até às 18h00», ou «Agora está fechado. Abre amanhã às 08h00» (KAM-681).

    So o horario que a loja escreveu: ninguem foi ver se a porta esta aberta. Quem abre daqui a uma semana ou
    mais nao leva o dia, porque «segunda» era a desta.
    """
    local = agora.astimezone(LUANDA)
    hoje, hora = local.date(), f"{local:%H:%M}"
    de_hoje = _intervalos(ponto, hoje)
    fecha = next((fim for abre, fim in de_hoje if abre <= hora < fim), None)
    if fecha is not None:
        if fecha != "24:00":
            return f"Agora está aberto, até às {fecha.replace(':', 'h')}"
        amanha = _intervalos(ponto, hoje + datetime.timedelta(days=1))
        if not amanha or amanha[0][0] != "00:00":
            return "Agora está aberto, até à meia-noite"
        fecha = amanha[0][1]
        return "Agora está aberto" if fecha == "24:00" else f"Agora está aberto, até às {fecha.replace(':', 'h')}"
    for i in range(DIAS_A_FRENTE):
        dia = hoje + datetime.timedelta(days=i)
        abre = next((a for a, _ in _intervalos(ponto, dia) if i or a > hora), None)
        if abre is not None:
            quando = "hoje" if i == 0 else "amanhã" if i == 1 else DIAS[dia.weekday()]
            return f"Agora está fechado. Abre {quando} às {abre.replace(':', 'h')}"
    return "Agora está fechado"


def detalhe(ponto: Mapping[str, Any], agora: datetime.datetime) -> str:
    """A linha da lista por baixo do nome: a morada, cortada se for preciso, e as horas de hoje."""
    hoje = f" · {horario_de_hoje(ponto, agora)}"
    return _titulo_de_linha(str(ponto["endereco"]), "", MAXIMO_DA_DESCRICAO - len(hoje)) + hoje


def linhas_do_ponto(
    ponto: Mapping[str, Any],
    agora: datetime.datetime,
    *,
    rotulo: str | None = "Levantar em",
    com_contacto: bool = False,
    so_hoje: bool = False,
    se_esta_aberto: bool = False,
) -> tuple[str, ...]:
    """As linhas de um ponto. `rotulo` a `None`: o nome nao se diz.

    Com `se_esta_aberto`, diz-se antes do resto se a loja esta aberta agora (KAM-681).
    Com `so_hoje`, o horario e o de hoje em vez do da semana, e os dias marcados que ai vem calam-se.

    O que vier nulo cala-se: numa encomenda ja criada, o COM da sempre o nome, e o resto so se
    conseguiu ler o ponto.
    """
    linhas = [] if rotulo is None else [f"{rotulo}: {ponto['nome']}"]
    if se_esta_aberto and ponto.get("horario"):
        linhas.append(aberto_agora(ponto, agora))
    if ponto.get("endereco"):
        linhas.append(f"Morada: {ponto['endereco']}")
    if ponto.get("horario"):
        quando = horario_de_hoje(ponto, agora) if so_hoje else horario_da_semana(ponto["horario"])
        linhas.append(f"Horário: {quando}")
        if not so_hoje and (diferentes := dias_diferentes(ponto, agora)):
            linhas.append(diferentes)
    contacto = str(ponto.get("contactoPublico") or "")
    if com_contacto and contacto:
        partes = (contacto[:4], contacto[4:7], contacto[7:10], contacto[10:])
        linhas.append(f"{ROTULO_DO_CONTACTO}: {' '.join(partes)}")
    if ponto.get("prontoDesde"):
        linhas.append(f"Previsão para levantar: a partir de {datahora_display(ponto['prontoDesde'])}")
    return tuple(linhas)


def factos_das_linhas(
    linhas: Sequence[str], proximo: Callable[[], str], lido_em: str
) -> tuple[Fact, ...]:
    return tuple(
        Fact(fact_id=proximo(), kind="store_line", value=linha, retrieved_at=lido_em)
        for linha in linhas
    )


def do_carrinho(
    levantamento: Mapping[str, Any],
    *,
    proximo: Callable[[], str],
    lido_em: str,
    agora: datetime.datetime,
) -> tuple[dict[str, Any], tuple[Fact, ...]]:
    """`(dados, facts)` do `levantamento` de uma proposta: o ponto, ou o que falta para o ter.

    Um motivo que nao se conhece trata-se como o `prazo`: nao se confirma nada, e o cliente
    pode tentar outra vez.
    """
    motivo = levantamento.get("motivo")
    if motivo is None:
        linhas = linhas_do_ponto(levantamento, agora)
        return {"id": str(levantamento["id"])}, factos_das_linhas(linhas, proximo, lido_em)
    pontos = tuple(levantamento.get("pontos") or ())
    facts = factos_das_linhas([detalhe(p, agora) for p in pontos], proximo, lido_em)
    return {
        "motivo": motivo if motivo in MOTIVOS else PRAZO,
        "pontos": tuple(
            {"id": str(p["id"]), "nome": str(p["nome"]), "fact_id": f.fact_id}
            for p, f in zip(pontos, facts, strict=True)
        ),
    }, facts


__all__ = [
    "LOJA_SEM_PONTOS",
    "MOTIVOS",
    "PONTO_EM_FALTA",
    "PONTO_INDISPONIVEL",
    "PONTO_SEM_STOCK",
    "PRAZO",
    "ROTULO_DO_CONTACTO",
    "aberto_agora",
    "detalhe",
    "dias_diferentes",
    "do_carrinho",
    "factos_das_linhas",
    "horario_da_semana",
    "horario_de_hoje",
    "linhas_do_ponto",
    "ponto_valido",
]
