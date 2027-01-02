"""Guardar e ler em que ponto esta a venda de uma conversa (KAM-416).

Escreve o AGR, no fim de cada turno do Vendedor; le quem quiser, pela `platform.estado_da_venda`
e so por ela (a razao esta na revisao que a cria). Que passo o turno deixou decide-o o
`verticais/vendedor/estado_da_venda.py`.

**Uma falha aqui nunca chega ao cliente**: a resposta ja saiu quando isto corre, e falhar o turno
repetia-o inteiro para gravar uma coluna. Fica o passo anterior, conta-se no registo, e o turno
seguinte escreve o dele.

**A retoma le aqui em que ponto estava quem voltou** (KAM-445), no turno em que o cliente so sauda e antes de o passo
desse turno se escrever: a resposta ja saiu, e nenhum cliente espera por esta leitura. O que ela da vai ao registo tal
e qual, sem uma linha de codigo por estado.

**O mesmo passo fica tambem na resposta do turno** (KAM-663): a conversa so guarda o ultimo, e a sequencia deles e o que
diz em que passo as compras param. Le-se pela `platform.abandono_por_passo`. Quem envia a resposta tranca a linha dela
enquanto fala com a Meta, e pode demorar segundos: o turno nao espera por isso, e o passo tenta-se outra vez depois dele.
"""

from __future__ import annotations

import asyncio
import datetime
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard

from ..contacto_vigente import contacto_vigente
from ..contexto import InvocacaoDoAgente
from ..saida import INICIO_DO_TURNO

#: Quanto o fim de um turno espera pela escrita, com a tranca da conversa tomada. *Proposta*.
PRAZO_S: Final = 2.0
#: O fio que perdeu o prazo continua a correr, e nao pode escrever por cima do turno seguinte. Por
#: isso o prazo parte-se: ate aqui tem de estar ligado, e a base recusa o que demore o resto.
PRAZO_DA_LIGACAO_S: Final = 1.0
PRAZO_NA_BASE: Final = "SET LOCAL statement_timeout = '900ms'"
#: KAM-663. Quanto se espera por uma resposta trancada, de cada vez, e os segundos ate cada nova tentativa. Somam mais do
#: que um envio a Meta com as repeticoes dele. *Proposta*.
PRAZO_DA_TRANCA: Final = "SET LOCAL lock_timeout = '100ms'"
ESPERAS_DA_RESPOSTA_S: Final = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0)

#: O que se regista de quem saudou e ainda nao tinha passo nenhum.
SEM_PASSO: Final = "nenhum"

SQL_LER: Final = "SELECT platform.estado_da_venda(%s::uuid)"

#: O vazio faz de nulo, que uma lista nao compara.
_SO_A_PARTIR_DE: Final = (
    "(%s::text[] IS NULL OR coalesce(platform.estado_da_venda(c.id), '') = ANY(%s::text[]))"
)
#: Um passo que nao fala de encomenda nenhuma larga a anterior: comecou outra venda.
SQL_GUARDAR: Final = (
    "UPDATE platform.conversations c SET estado_da_venda = %s, venda_order_id = NULL "
    f"WHERE c.tenant_id = %s AND c.id = %s AND {_SO_A_PARTIR_DE}"
)
#: O `contact_id` no predicado: o numero vem de um toque, e o de outro cliente nao escreve nada. Um
#: botao de pagar de um pedido que ja nao se paga tambem nao.
SQL_GUARDAR_COM_A_ENCOMENDA: Final = (
    "UPDATE platform.conversations c SET estado_da_venda = %s, venda_order_id = o.id "
    "FROM platform.orders_mirror o "
    "WHERE c.tenant_id = %s AND c.id = %s AND o.tenant_id = c.tenant_id "
    f"AND {contacto_vigente('o')} = c.contact_id AND %s IN (o.id::text, o.numero_publico) "
    "AND (%s <> 'pagamento_pendente' OR o.estado = 'aguarda_pagamento')"
)
#: Sem declaracao por confirmar nao escreve nada: a loja ja respondeu, e a encomenda di-lo.
SQL_GUARDAR_COM_A_DECLARADA: Final = (
    "UPDATE platform.conversations c SET estado_da_venda = %s, venda_order_id = o.id "
    "FROM platform.orders_mirror o "
    "WHERE c.tenant_id = %s AND c.id = %s AND o.tenant_id = c.tenant_id AND o.id = ("
    "SELECT p.order_id FROM platform.payment_charges p JOIN platform.orders_mirror d "
    "ON d.tenant_id = p.tenant_id AND d.id = p.order_id "
    f"WHERE d.tenant_id = c.tenant_id AND {contacto_vigente('d')} = c.contact_id "
    "AND p.estado = 'pendente_confirmacao' ORDER BY p.atualizado_at DESC, p.id LIMIT 1)"
)
#: KAM-663. A resposta do turno reconhece-se pelo inicio dele, que e o que todas levam, qualquer que seja a `chave`.
SQL_GUARDAR_NA_RESPOSTA: Final = (
    "UPDATE platform.agent_replies SET passo_da_venda = %s "
    "WHERE tenant_id = %s AND conversation_id = %s AND turno_iniciado_em = %s"
)


@dataclass(frozen=True, slots=True)
class PassoDaVenda:
    """O que o turno manda guardar."""

    estado: str
    #: O `order_id` ou o numero publico da encomenda de que o passo fala.
    encomenda: str | None = None
    #: O cliente disse que pagou: a encomenda e a ultima dele com a declaracao por confirmar.
    declarada: bool = False
    #: So se escreve se a conversa estiver num destes; `None` escreve sempre.
    so_a_partir_de: tuple[str | None, ...] | None = None
    #: O que se perguntou dentro do passo (o bairro, o nome), que so a resposta guarda.
    detalhe: str | None = None


def ler(ligacao: Any, tenant_id: str, conversation_id: str) -> str | None:
    """O estado de agora, ou `None` se a conversa nao tem nenhum ou nao se ve."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(PRAZO_NA_BASE)
        cursor.execute(SQL_LER, (conversation_id,))
        linha = cursor.fetchone()
    return None if linha is None else linha[0]


def guardar(ligacao: Any, tenant_id: str, conversation_id: str, passo: PassoDaVenda) -> bool:
    """Escreve o passo, e diz se o escreveu. Uma encomenda que nao e deste contacto nao escreve nada."""
    quem = (passo.estado, tenant_id, conversation_id)
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(PRAZO_NA_BASE)
        if passo.declarada:
            cursor.execute(SQL_GUARDAR_COM_A_DECLARADA, quem)
        elif passo.encomenda is not None:
            cursor.execute(SQL_GUARDAR_COM_A_ENCOMENDA, (*quem, passo.encomenda, passo.estado))
        else:
            partida = passo.so_a_partir_de
            lista = None if partida is None else [e or "" for e in partida]
            cursor.execute(SQL_GUARDAR, (*quem, lista, lista))
        return bool(cursor.rowcount == 1)


def guardar_na_resposta(
    ligacao: Any, tenant_id: str, conversation_id: str, passo: PassoDaVenda, inicio: datetime.datetime
) -> bool:
    """Escreve o passo na resposta do turno, **noutra transaccao**: quem a envia tranca a linha enquanto fala com a
    Meta, e uma espera aqui nao pode desfazer o passo da conversa. Diz se havia resposta; levanta com ela trancada."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(PRAZO_NA_BASE)
        cursor.execute(PRAZO_DA_TRANCA)
        cursor.execute(
            SQL_GUARDAR_NA_RESPOSTA, (passo.detalhe or passo.estado, tenant_id, conversation_id, inicio)
        )
        return bool(cursor.rowcount)


class GuardaDoEstadoDaVenda:
    """A porta `ao_acabar` do `ExecutorDeTurnos`: uma ligacao `kamba_app` por escrita."""

    __slots__ = ("_abrir", "_aviso", "_esperas", "_passo", "_por_gravar", "_relogio", "_retomou", "_voltou")

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        passo_do_turno: Callable[[Any, float], PassoDaVenda | None],
        aviso: Callable[[str], None],
        relogio: Callable[[], float] = time.time,
        *,
        voltou: Callable[[Any], bool] = lambda _fim: False,
        retomou: Callable[[str, str], None] = lambda _tenant_id, _estado: None,
        esperas: tuple[float, ...] = ESPERAS_DA_RESPOSTA_S,
    ) -> None:
        """`voltou` diz se o turno foi uma saudacao; `retomou` recebe a loja e o estado de antes dela."""
        self._abrir = abrir_ligacao
        self._passo = passo_do_turno
        self._aviso = aviso
        self._relogio = relogio
        self._voltou = voltou
        self._retomou = retomou
        self._esperas = esperas
        #: As respostas que estavam trancadas. O ciclo de eventos so guarda uma referencia fraca a cada tarefa.
        self._por_gravar: set[asyncio.Task[None]] = set()

    def _guardar(self, invocacao: InvocacaoDoAgente, passo: PassoDaVenda, voltou: bool) -> bool:
        limite = time.monotonic() + PRAZO_DA_LIGACAO_S
        ligacao = self._abrir()
        try:
            if time.monotonic() > limite:
                raise TimeoutError
            if voltou:
                antes = ler(ligacao, invocacao.tenant_id, invocacao.conversation_id)
                self._retomou(invocacao.tenant_id, antes or SEM_PASSO)
                if time.monotonic() > limite:  # A leitura gastou o tempo da escrita.
                    raise TimeoutError
            return guardar(ligacao, invocacao.tenant_id, invocacao.conversation_id, passo)
        finally:
            ligacao.close()

    def _tentar(self, invocacao: InvocacaoDoAgente, passo: PassoDaVenda, inicio: datetime.datetime) -> bool:
        ligacao = self._abrir()
        try:
            return guardar_na_resposta(ligacao, invocacao.tenant_id, invocacao.conversation_id, passo, inicio)
        finally:
            ligacao.close()

    async def _na_resposta(
        self, invocacao: InvocacaoDoAgente, passo: PassoDaVenda, inicio: datetime.datetime
    ) -> None:
        """Grava o passo na resposta, e tenta outra vez enquanto a linha estiver presa. **O que se perde, diz-se.**

        shortcut: um processo que para a meio perde os passos que esperavam, quando a conta do abandono decidir dinheiro.
        """
        for espera in (*self._esperas, None):
            try:
                if not await asyncio.to_thread(self._tentar, invocacao, passo, inicio):
                    self._aviso("passo_sem_resposta")
                return
            except Exception:  # noqa: BLE001 — a tranca do envio, ou a base em baixo
                if espera is None:
                    self._aviso("passo_por_gravar")
                    return
                await asyncio.sleep(espera)

    async def acabar_de_gravar(self) -> None:
        """Espera pelas respostas que ainda estavam por gravar. So os ensaios a chamam."""
        await asyncio.gather(*self._por_gravar)

    async def ao_acabar(self, invocacao: InvocacaoDoAgente, fim: Any) -> None:
        """O turno acabou com o estado `fim`. Nao levanta."""
        try:
            passo = self._passo(fim, self._relogio())
            if passo is not None:
                guardou = await asyncio.wait_for(
                    asyncio.to_thread(self._guardar, invocacao, passo, self._voltou(fim)), PRAZO_S
                )
                inicio = INICIO_DO_TURNO.get()
                # O que a conversa recusou, a resposta nao diz.
                if guardou and inicio is not None:
                    tarefa = asyncio.create_task(self._na_resposta(invocacao, passo, inicio))
                    self._por_gravar.add(tarefa)
                    tarefa.add_done_callback(self._por_gravar.discard)
        except Exception as erro:  # noqa: BLE001 — ver a docstring do modulo
            # A classe, e nunca a mensagem: a do driver pode trazer valores da linha.
            self._aviso(type(erro).__name__.lower())
