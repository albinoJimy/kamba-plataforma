"""Quem tem a palavra: a leitura que o criterio 6 obriga.

Uma consulta, contra a base, dentro de `kamba_core.tenant_guard.tx`. O SQL esta
em `consultas.py` e e **esse** que a *suite* do *gate* 8 corre; aqui esta so o
que o chama.

## Porque e que esta num modulo proprio

Porque e a unica coisa que o turno le da base antes de decidir, e porque e o
sitio onde tres coisas se juntam e nenhuma delas e obvia:

1. **O contexto de RLS vem do `tenant_id` da invocacao e de nenhum outro sitio.**
   E o ADR-015 e o DoD deste ticket. O `tenant_guard.tx` recusa um `tenant` que
   nao seja um UUID e nao escreve o valor em registo nenhum.
2. **Zero linhas nao e `bot`.** Devolve-se `None`, e o `turno.py` trata-o como
   «nao entra no grafo». Tres situacoes dao zero linhas — a conversa nao
   existe, foi apagada, ou o contexto e de outro *tenant* — e as tres tem a
   mesma resposta certa. Um `or 'bot'` aqui era o furo de isolamento mais
   barato que este ticket podia ter: bastava o contexto estar trocado para o
   AGR correr um turno sobre a conversa de outro.
3. **O driver e sincrono e o AGR e `asyncio`.** O `pg8000` e a escolha da casa
   (`db/requirements/migrations.in`) e e sincrono; a consulta vai a um
   *executor*, com uma ligacao por *worker*. Chamar o driver na *event loop*
   serializava o AGR inteiro na latencia da base.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from kamba_core import tenant_guard

from .consultas import SQL_CONTACTO_BLOQUEADO, SQL_NOME_DA_LOJA, SQL_PALAVRA_DA_CONVERSA
from .contexto import InvocacaoDoAgente
from .dono.accoes import SQL_PAPEL_DO_CONTACTO
from .ligacao import aproveitar
from .turno import Palavra


def ler_palavra_sincrono(ligacao: Any, invocacao: InvocacaoDoAgente) -> Palavra | None:
    """A leitura, com uma ligacao DB-API transaccional. Devolve `None` sem linha.

    Os quatro `%s` sao posicionais e a ordem e a do texto do SQL: o `EXISTS`
    aparece primeiro, pelo que os dois primeiros argumentos sao dele. Trocar
    dois aqui nao da erro — da a resposta de outra conversa, e e por isso que
    esta ordem esta escrita na *docstring* da consulta e ha um teste que a
    confronta contra a base.
    """
    with tenant_guard.tx(ligacao, invocacao.tenant_id) as cursor:
        cursor.execute(
            SQL_PALAVRA_DA_CONVERSA,
            (
                invocacao.tenant_id,
                invocacao.conversation_id,
                invocacao.tenant_id,
                invocacao.conversation_id,
            ),
        )
        linha = cursor.fetchone()
    if linha is None:
        return None
    return Palavra(modo=str(linha[0]), handoff_a_espera=bool(linha[1]))


def leitor(abrir_ligacao: Callable[[], Any]) -> Callable[[InvocacaoDoAgente], Any]:
    """A porta `ler_palavra` do `ExecutorDeTurnos`, sobre uma ligacao propria.

    A ligacao abre-se a primeira leitura e fica. Nao ha *pool* aqui: um
    *worker* faz uma leitura por turno e os turnos do *worker* sao em serie, pelo
    que um *pool* era uma caixa vazia com um nome grande. O `asyncio.Lock`
    continua a ser preciso — o `pg8000` nao e seguro para uso concorrente na
    mesma ligacao, e duas corrotinas na mesma tomada entrelacam as respostas.
    """
    estado: dict[str, Any] = {"ligacao": None}
    exclusiva = asyncio.Lock()

    async def ler(invocacao: InvocacaoDoAgente) -> Palavra | None:
        async with exclusiva:
            # Na *thread*: abrir vai a rede e pode esperar por uma vaga (KAM-494), e aqui parava os turnos todos.
            estado["ligacao"] = await asyncio.to_thread(aproveitar, estado["ligacao"], abrir_ligacao)
            try:
                return await asyncio.to_thread(
                    ler_palavra_sincrono, estado["ligacao"], invocacao
                )
            except Exception:
                # A mesma razao do `trancas.py`: uma ligacao quebrada que fique
                # guardada faz **todos** os turnos deste processo falharem ate
                # alguem reiniciar o servico. Larga-se, a excepcao sobe (o *job*
                # volta a fila) e a tentativa seguinte abre outra.
                ligacao, estado["ligacao"] = estado["ligacao"], None
                try:
                    ligacao.close()
                except Exception:  # noqa: BLE001 — ja esta quebrada
                    pass
                raise

    return ler


def contacto_bloqueado_sincrono(ligacao: Any, invocacao: InvocacaoDoAgente) -> bool:
    """O contacto do turno esta bloqueado? Zero linhas e **bloqueado**.

    A conversa ja se leu antes (a palavra), pelo que um contacto que nao se le
    e uma incoerencia ou um contexto de RLS trocado — e a porta fecha, pela
    razao do ponto 2 desta nota: um `or False` aqui corria o turno sobre um
    contacto que nao se conseguiu ver.
    """
    with tenant_guard.tx(ligacao, invocacao.tenant_id) as cursor:
        cursor.execute(
            SQL_CONTACTO_BLOQUEADO, (invocacao.tenant_id, invocacao.contact_id)
        )
        linha = cursor.fetchone()
    return True if linha is None else bool(linha[0])


def leitor_de_contacto(
    abrir_ligacao: Callable[[], Any],
) -> Callable[[InvocacaoDoAgente], Any]:
    """A leitura do contacto da porta `admitir` (KAM-186), uma ligacao por leitura.

    Uma ligacao por leitura e nao uma guardada, como o `LeitorDeEntitlements`:
    a leitura e uma por turno e corre num *executor*, e uma tomada guardada
    pedia o `asyncio.Lock` do `leitor` acima para nada.
    """

    def ler(invocacao: InvocacaoDoAgente) -> bool:
        ligacao = abrir_ligacao()
        try:
            return contacto_bloqueado_sincrono(ligacao, invocacao)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a leitura ja aconteceu
                pass

    async def bloqueado(invocacao: InvocacaoDoAgente) -> bool:
        return await asyncio.to_thread(ler, invocacao)

    return bloqueado


def papel_do_contacto_sincrono(ligacao: Any, tenant_id: str, contact_id: str) -> str | None:
    """O papel **actual** do contacto (KAM-211), ou `None` se nao se ve.

    A consulta e a das accoes sensiveis (`SQL_PAPEL_DO_CONTACTO`), e nao uma
    copia: so um contacto vivo — nem apagado nem fundido — tem papel. Zero
    linhas e `None`, e quem le trata `None` como `cliente`: um contacto que nao
    se ve nao e dono (a regra da lista de permitidos do `personaDe`).
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_PAPEL_DO_CONTACTO, (tenant_id, contact_id))
        linha = cursor.fetchone()
    return None if linha is None else linha[0]


def leitor_de_papel(
    abrir_ligacao: Callable[[], Any],
) -> Callable[[str, str], Any]:
    """A porta `papel_do_contacto` da `PortaDeGrafos.da_thread` (KAM-211, «Retoma»).

    Uma ligacao por leitura, pela razao do `leitor_de_contacto`: a retoma e
    rara (um *handoff* que acaba, um rascunho decidido) e corre num *executor*.
    Uma excepcao **sobe**: a retoma resolve o grafo antes do CAS, e sem papel
    lido a rota responde 503 sem escrever nada — a mesma promessa da falta de
    *checkpoint*.
    """

    def ler(tenant_id: str, contact_id: str) -> str | None:
        ligacao = abrir_ligacao()
        try:
            return papel_do_contacto_sincrono(ligacao, tenant_id, contact_id)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a leitura ja aconteceu
                pass

    async def papel(tenant_id: str, contact_id: str) -> str | None:
        return await asyncio.to_thread(ler, tenant_id, contact_id)

    return papel


def nome_da_loja_sincrono(ligacao: Any, tenant_id: str) -> str | None:
    """O `tenants.nome` do *tenant* (KAM-235), ou `None` se nao se ve.

    `None` nao e erro: a apresentacao cai para a frase sem nome, e o teste ponta
    a ponta da `sem_resposta` — o lado seguro. Um erro de base **sobe**.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_NOME_DA_LOJA, (tenant_id,))
        linha = cursor.fetchone()
    return None if linha is None or linha[0] is None else str(linha[0])


def leitor_da_loja(
    abrir_ligacao: Callable[[], Any],
) -> Callable[[str], Any]:
    """A porta `nome_da_loja` da `PortaDeGrafos.do_turno` (KAM-235).

    Uma ligacao por leitura, num *executor*, pela razao do `leitor_de_contacto`.
    """

    def ler(tenant_id: str) -> str | None:
        ligacao = abrir_ligacao()
        try:
            return nome_da_loja_sincrono(ligacao, tenant_id)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a leitura ja aconteceu
                pass

    async def nome(tenant_id: str) -> str | None:
        return await asyncio.to_thread(ler, tenant_id)

    return nome
