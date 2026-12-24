"""O ponto de levantamento da loja, dito ao cliente (KAM-397).

O COM le os pontos, escolhe ou recusa, e devolve os dados crus (`levantamento` do
`propose-cart` e do `create-order`). Aqui passam a **linhas inteiras**, cada uma um *fact*
`store_line`: uma morada e um horario tem digitos, e a regra do ADR-007 e que um numero so sai
por um *fact*. O *renderer* escreve a linha tal e qual, e a camada 2 so aceita a que for igual.

As horas sao as da loja, na hora de Luanda, como a `platform.pickup_points` as guarda.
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
LOJA_SEM_PONTOS: Final = "loja_sem_pontos"
PRAZO: Final = "prazo"
MOTIVOS: Final = (PONTO_EM_FALTA, PONTO_INDISPONIVEL, LOJA_SEM_PONTOS, PRAZO)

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


def horario_de_hoje(horario: Sequence[str], agora: datetime.datetime) -> str:
    dia = horario[agora.astimezone(LUANDA).weekday()]
    if not dia:
        return "hoje fechado"
    return "hoje a qualquer hora" if dia == _DIA_INTEIRO else f"hoje {_horas(dia, '-')}"


def detalhe(ponto: Mapping[str, Any], agora: datetime.datetime) -> str:
    """A linha da lista por baixo do nome: a morada, cortada se for preciso, e as horas de hoje."""
    hoje = f" · {horario_de_hoje(ponto['horario'], agora)}"
    return _titulo_de_linha(str(ponto["endereco"]), "", MAXIMO_DA_DESCRICAO - len(hoje)) + hoje


def linhas_do_ponto(
    ponto: Mapping[str, Any],
    *,
    rotulo: str | None = "Levantar em",
    com_contacto: bool = False,
    so_hoje: datetime.datetime | None = None,
) -> tuple[str, ...]:
    """As linhas de um ponto. `rotulo` a `None`: o nome nao se diz.

    Com `so_hoje` (o instante de agora), o horario e o de hoje em vez do da semana.

    O que vier nulo cala-se: numa encomenda ja criada, o COM da sempre o nome, e o resto so se
    conseguiu ler o ponto.
    """
    linhas = [] if rotulo is None else [f"{rotulo}: {ponto['nome']}"]
    if ponto.get("endereco"):
        linhas.append(f"Morada: {ponto['endereco']}")
    if ponto.get("horario"):
        horario = ponto["horario"]
        quando = horario_da_semana(horario) if so_hoje is None else horario_de_hoje(horario, so_hoje)
        linhas.append(f"Horário: {quando}")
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
        linhas = linhas_do_ponto(levantamento)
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
    "PRAZO",
    "ROTULO_DO_CONTACTO",
    "detalhe",
    "do_carrinho",
    "factos_das_linhas",
    "horario_da_semana",
    "horario_de_hoje",
    "linhas_do_ponto",
    "ponto_valido",
]
