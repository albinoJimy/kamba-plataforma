"""Os argumentos das seis tools de Servicos (§6.2), e so os argumentos.

## Porque e que os modelos estao aqui e os executores nao

A razao e a do `tls/vendedor.py`, palavra por palavra: o que falta para uma
entrada do catalogo passar de `declarada` a `ligada` sao duas coisas — o
**modelo** dos argumentos, que e contrato e nasce do canon, e o **executor**, que
fala com o COM. Entregar as cinco `ligadas` com executores de ensaio punha o
`catalogo_do_piloto()` a servir horas inventadas a quem o chamasse em producao, e
o `invoke` nao tem como distinguir um executor de ensaio de um real: dava um
`ToolResult` `ok` com *facts* `datetime` que nenhuma agenda tem, e o validador de
citacao **aceita-os** — sao *facts* de uma tool. Seria confirmar a um cliente uma
marcacao que nao existe.

Por isso: os modelos aqui, as seis entradas continuam `declaradas` no
`catalogo.py`, e os executores de ensaio vivem em `verticais/servicos/fakes.py`,
de onde nenhum arranque os importa.

## O credor destas cinco entradas, e porque e que ele nao se consegue corrigir

O `catalogo.py` poe `CREDOR_DE_SERVICOS = "KAM-035"`, e a regra da casa e que o
credor de uma entrada `declarada` e «o ticket que a **liga**». O KAM-031 corrigiu
o dele de `KAM-031` para os tickets que ligam cada backend (KAM-043, KAM-044,
KAM-046, KAM-061).

**Para Servicos nao ha ticket equivalente, e mediu-se:** o modulo que faz a
agenda existir e o **KAM-047**, que fundiu — pelo que apontar para ele era um
ponteiro morto. E o que falta nao e o modulo: e o caminho entre o AGR (Python) e
o modulo `servicos` (TypeScript, no COM). Nenhuma linha do §4 do
`specs/INDICE.md` o nomeia; o KAM-048 e lembretes e o KAM-046 e o analogo do
Vendedor, para encomendas.

O credor fica, portanto, **a apontar para este ticket**, e isso **nao** e
conformidade: e a declaracao de que falta um ticket. Esta escrito na seccao de
verificacao do bloco e na hipotese devolvida ao fundador — abrir o ticket e
alterar o backlog mestre, que e L1 e nao cabe neste PR.

## O `slot_id` e o `hold_id` nao levam padrao, e isso e decisao

Os dois sao **opacos** (KAM-047: o `VALIDATION_ERROR` do modulo e «o `slot_id`
nao foi emitido por este backend»), e um padrao adivinhado aqui recusava um
identificador real no dia em que ele chegasse. Quem valida a **proveniencia** e o
backend, que e quem os emitiu. O que se verifica aqui e o comprimento, que e o
que impede um argumento absurdo de atravessar a rede.

## O `hold_slot` prende, o `book_slot` confirma, o `get_availability` so le

O §8.2 fixa o botao `confirm:{hold_id}`, e o passo 4 do `invoke` exige que uma
tool de escrita traga o botao: no momento de criar o *hold* ainda nao ha
`hold_id` para ele citar. O KAM-035 punha o `get_availability` a tomar o *hold*
quando o pedido estreitava a um intervalo, declarado como proposta (`ANALISE-40`,
H1; divida 146).

**O fundador escolheu a outra saida a 2026-12-23 (KAM-436): uma tool propria, e
consultar horas nunca altera a agenda.** Logo:

* o `get_availability` (`read`) devolve opcoes e mais nada;
* o `hold_slot` (`write`, com o passo 4 dispensado e a razao escrita) prende por
  um prazo curto a hora que o cliente escolheu, e devolve o `hold_id`;
* o `book_slot` (`write`, botao `confirm:{hold_id}`) confirma esse *hold*, e e o
  `confirmBooking` do modulo.
"""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from .especificacoes import EspecificacaoDeTool, Executor

#: O comprimento maximo de um identificador opaco do modulo `servicos`. Tem
#: **um dono so**, e e esta constante: os modelos abaixo leem-na daqui.
LIMITE_DE_ID: Final = 64

#: O comprimento maximo de um `slot_id`, que **nao** e um uuid: e o *token*
#: assinado do modulo `servicos`, e mede 190 caracteres. O valor e o do
#: `MAXIMO_DO_SLOT_ID` de `services/com/src/servicos/slots.ts`, e ha ensaio a
#: confrontar os dois. Com o `LIMITE_DE_ID`, que era o que o
#: `reschedule_booking` usava, todo o `slot_id` verdadeiro saia
#: `VALIDATION_ERROR` — e so o duplo, que os faz curtos, passava.
LIMITE_DE_SLOT_ID: Final = 256

#: O credor que falta. **Nao e um `KAM-NNN`**, e e de proposito: o `CREDOR` do
#: `especificacoes.py` exige a forma `KAM-\\d{3}`, pelo que esta constante nao
#: entra num campo `credor` — existe para que a lacuna tenha um nome no codigo e
#: nao so em prosa. Ver a nota do modulo.
CREDOR_EM_FALTA: Final = (
    "falta o ticket que liga o AGR ao modulo `servicos` do COM (ver tls/servicos.py)"
)


class ArgumentosDeListServices(BaseModel):
    """`list_services()` — §6.2, sem argumentos.

    **Sem campos e com `extra="forbid"`**: o `__post_init__` do
    `EspecificacaoDeTool` recusa um modelo sem ele, e aqui ele e o que faz um
    argumento inventado pelo modelo dar `VALIDATION_ERROR` no passo 3 em vez de
    ser ignorado em silencio.
    """

    model_config = ConfigDict(extra="forbid")


class ArgumentosDeGetAvailability(BaseModel):
    """`get_availability(serviço, intervalo)` — devolve *facts* `datetime`.

    O `intervalo` do §6.2 entra como **dois campos anulaveis** e nao como um
    objecto: o `getAvailability` do modulo recebe `{deAt?, ateAt?}` com os dois
    opcionais, e um objecto obrigatorio com campos opcionais dentro obrigava o
    modelo a produzir `{}` para dizer «sem intervalo» — que e um argumento a
    mais a dizer nada.

    **Os dois sao instantes UTC em ISO-8601**, e a validacao e de forma e nao de
    semantica: `de_at` depois de `ate_at` e um intervalo vazio e o backend
    devolve zero opcoes, que e a resposta certa. Recusa-lo aqui obrigava este
    modulo a saber o que e um intervalo valido para uma agenda.
    """

    model_config = ConfigDict(extra="forbid")

    service_id: str = Field(min_length=1, max_length=LIMITE_DE_ID)
    de_at: str | None = Field(default=None, min_length=1, max_length=40)
    ate_at: str | None = Field(default=None, min_length=1, max_length=40)


class ArgumentosDeHoldSlot(BaseModel):
    """`hold_slot(slot_id, booking_id?)` — classe `write`, sem botao (KAM-436).

    O `slot_id` e o que o `get_availability` devolveu, e o backend recusa um que
    ele nao tenha assinado: prende-se uma hora oferecida, nunca uma inventada.

    O `booking_id` e a marcacao que esta hora vai substituir, numa remarcacao.
    Sem ele, prender a hora nova gastava uma marcacao do limite mensal por cada
    mudanca de hora; com ele, o backend confere que a marcacao e do contacto.
    """

    model_config = ConfigDict(extra="forbid")

    slot_id: str = Field(min_length=1, max_length=LIMITE_DE_SLOT_ID)
    booking_id: str | None = Field(
        default=None, min_length=1, max_length=LIMITE_DE_ID
    )


class ArgumentosDeBookSlot(BaseModel):
    """`book_slot(hold_id)` — classe `write`, botao `confirm:{hold_id}`.

    **`hold_id` e nao `slot_id`**, pela normalizacao que os *Detalhes Tecnicos*
    do bloco mandam e pela leitura que a nota do modulo escreve: esta tool
    confirma um *hold* que o `hold_slot` tomou, e o campo que o botao cita
    tem de ser o campo que a tool recebe — senao o passo 4 do `invoke` compara
    duas coisas diferentes e a verificacao da confirmacao fica decorativa.
    """

    model_config = ConfigDict(extra="forbid")

    hold_id: str = Field(min_length=1, max_length=LIMITE_DE_ID)


class ArgumentosDeCancelBooking(BaseModel):
    """`cancel_booking(id)` — ambito tenant **e** contacto (§6.2)."""

    model_config = ConfigDict(extra="forbid")

    booking_id: str = Field(min_length=1, max_length=LIMITE_DE_ID)


class ArgumentosDeRescheduleBooking(BaseModel):
    """`reschedule_booking(id, novo_slot, hold_id)` — atomica (cancela e marca).

    A atomicidade e do modulo `servicos` (KAM-047, `rescheduleBooking`), e nao
    de dois argumentos: o que este modelo garante e que a operacao se pede
    **numa** chamada. Dois argumentos em duas tools eram duas transacoes, e uma
    falha a meio deixava o cliente sem nenhuma das duas marcacoes — que e o que
    o criterio 7 proibe pelo nome.
    """

    model_config = ConfigDict(extra="forbid")

    booking_id: str = Field(min_length=1, max_length=LIMITE_DE_ID)
    slot_id: str = Field(min_length=1, max_length=LIMITE_DE_SLOT_ID)
    #: O *hold* da hora nova (KAM-436), e e o que o botao cita. Citava o
    #: `booking_id`, que e o mesmo para todas as horas: quem mudasse de ideias
    #: ficava com dois botoes iguais no ecra, e o velho confirmava a hora nova.
    hold_id: str = Field(min_length=1, max_length=LIMITE_DE_ID)


#: O modelo de cada tool de Servicos, pelo nome canonico. **Seis e nao sete**:
#: o `get_store_info` e das duas verticais (§6.2, «ambas») e e a unica `ligada`
#: do catalogo — o modelo e o executor dele estao em `tls/get_store_info.py`.
MODELOS: Final = {
    "list_services": ArgumentosDeListServices,
    "get_availability": ArgumentosDeGetAvailability,
    "hold_slot": ArgumentosDeHoldSlot,
    "book_slot": ArgumentosDeBookSlot,
    "cancel_booking": ArgumentosDeCancelBooking,
    "reschedule_booking": ArgumentosDeRescheduleBooking,
}

#: O backend de cada uma (§6.2), que e a unidade do disjuntor (§6.5). As seis
#: falam com o COM, onde vive o modulo `servicos`.
BACKENDS: Final = {nome: "com" for nome in MODELOS}

#: A classe de cada uma. **Nenhuma e `money`**: um sinal de marcacao usa o PAY
#: «como no Vendedor» (§8.2), e quem cobra e o `criar_pedido` — nao estas. Das
#: quatro de escrita, tres exigem botao de confirmacao (§6.1 passo 4); o
#: `hold_slot` dispensa-o, pela razao do `RAZAO_DA_DISPENSA_DO_HOLD`.
CLASSES: Final = {
    "list_services": "read",
    "get_availability": "read",
    "hold_slot": "write",
    "book_slot": "write",
    "cancel_booking": "write",
    "reschedule_booking": "write",
}

#: O campo que o botao de confirmacao cita, por tool. `None` nas de leitura
#: e no `hold_slot`, que e quem cria o que o botao vai citar.
#:
#: **O `cancel_booking` e o `reschedule_booking` citam o `booking_id`** e nao um
#: `hold_id`: nao ha *hold* numa marcacao que ja existe, e o §6.2 escreve «botao»
#: para as duas sem dizer qual. O que o passo 4 exige e que o botao cite o
#: **argumento** que identifica o que se altera, e nas duas ele e o `booking_id`.
CAMPO_DE_CONFIRMACAO: Final = {
    "list_services": None,
    "get_availability": None,
    "hold_slot": None,
    "book_slot": "hold_id",
    "cancel_booking": "booking_id",
    "reschedule_booking": "hold_id",
}


#: A razao da dispensa do passo 4 do `hold_slot` (decisao do fundador de
#: 2026-12-23, KAM-436). Fica na especificacao pela razao da do `submit_quote`.
RAZAO_DA_DISPENSA_DO_HOLD: Final = (
    "so prende por um prazo curto a hora que o cliente escolheu, uma por contacto, e "
    "propoe o botao confirm:{hold_id}; a marcacao so nasce com esse botao, e sem ele a "
    "hora volta a ficar livre"
)


def especificacoes_de_servicos(
    executores: dict[str, Executor],
) -> tuple[EspecificacaoDeTool, ...]:
    """As seis `ligadas`, com os executores que quem chama fornecer.

    Levanta se faltar um executor: uma especificacao com modelo e sem executor
    nao e construivel (o invariante do `EspecificacaoDeTool`), e um catalogo meio
    ligado era pior do que nenhum — a tool aparecia ao modelo e recusava.
    """
    faltam = sorted(set(MODELOS) - set(executores))
    if faltam:
        raise KeyError(f"sem executor para {faltam}")
    return tuple(
        EspecificacaoDeTool(
            nome=nome,
            klass=CLASSES[nome],
            backend=BACKENDS[nome],
            modelo=modelo,
            executor=executores[nome],
            campo_de_confirmacao=CAMPO_DE_CONFIRMACAO[nome],
            confirmacao_dispensada=(
                RAZAO_DA_DISPENSA_DO_HOLD if nome == "hold_slot" else None
            ),
        )
        for nome, modelo in MODELOS.items()
    )
