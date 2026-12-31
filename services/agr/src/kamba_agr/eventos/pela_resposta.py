"""A `PortaDeNotificacao` pela resposta do AGR (KAM-221, sobre o KAM-224).

A porta do cliente do KAM-038 era o `OutboundPorLigar`: devolvia sempre
`sem_template`, e nada saia. Desde o KAM-224 a resposta do AGR sai como uma
linha da `platform.agent_replies` e um `agent.replied`, que o consumidor
`outbound` do `worker-canal` entrega pelo `Saida` do KAM-015. Esta porta e
essa saida, vista de quem notifica um cliente fora de um turno dele: a
proposta do Orcamento expresso, a libertacao da janela e a mensagem das 24 h.

## Quem escolhe entre o texto e o *template* e o AGR (opcao A)

Decisao da coordenacao do lote 13, de 2026-11-19 (bloco do KAM-221). O estado
do pedido depende do desfecho — `enviado` com o texto, `aguarda_janela` com o
*template* — e escreve-se **antes** de o consumidor saber da janela. Por isso a
porta le a `conversations.window_expires_at` e escolhe aqui, com uma margem de
cinco minutos (*proposta*): uma janela que fecha antes disso conta como fechada.
O consumidor obedece e **nunca troca sozinho**.

Com a janela fechada (ou perto disso) a porta grava a resposta **com o
*template*** da notificacao e os seus parametros (`template_nome`,
`template_parametros`, revisao `0076`) e devolve `template`; o
`efeitoDoOutbound` monta entao um corpo de *template*. Se o `Saida` ainda assim
recusar o texto por janela fechada — a corrida da margem —, o efeito regista a
resposta como `recusada` e a linha fica sem `entregue_at`; quem a volta a
emitir com o *template* e a volta seguinte do *job* (`reemitir_pela_janela`
do `tls/orcamento.py`).

## Fora do modo `bot` nao sai nada

Numa conversa com um humano ou com o dono, o `PreSendGuard` do KAM-018
recusava o envio do bot, de texto ou de *template*, e a proposta ficava
`enviado` sem ter saido. A porta devolve `sem_template`, que e o desfecho do
`OutboundPorLigar` e o do criterio 6 do KAM-038: nao envia, e o pedido fica
como estava. O mesmo para uma conversa que nao existe.

## A repeticao

A chave da notificacao e a `agent_replies.chave`, e o `UNIQUE (tenant_id,
chave)` faz o segundo `INSERT` nao inserir nem emitir. Uma chave que ja tinha
resposta devolve o desfecho que a janela de agora escolhe, e nao o da linha que
ficou: quem chama da a mesma chave so a mesma mensagem.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard

from .. import loja_parada
from ..saida import RespostaInvalidaError, emitir_resposta, titulo_do_botao
from .notificacao import Notificacao, NotificacaoIndisponivel

#: Quanto antes do fim da janela a porta ja a da por fechada. *Proposta* da
#: coordenacao do lote 13 (2026-11-19): cobre o caminho entre a escolha aqui e
#: o envio no `worker-canal`, que le a mesma coluna com o seu relogio.
MARGEM_DA_JANELA: Final = datetime.timedelta(minutes=5)

#: O unico modo em que o bot envia (`MODO_POR_OMISSAO` do `modos/guarda.ts`).
MODO_DO_BOT: Final = "bot"

#: A janela e o modo da conversa, com a RLS do tenant. As mesmas duas colunas
#: que o `SQL_JANELA` do Outbound le (`outbound/consultas.ts`).
SQL_JANELA_DA_CONVERSA: Final = (
    "SELECT window_expires_at, mode FROM platform.conversations "
    "WHERE tenant_id = %s AND id = %s"
)

LIVRE: Final = "livre"
TEMPLATE: Final = "template"
SEM_TEMPLATE: Final = "sem_template"


def _agora() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def janela_aberta(
    linha: tuple | None,
    agora: datetime.datetime,
    margem: datetime.timedelta = MARGEM_DA_JANELA,
) -> bool:
    """Se o texto livre pode sair: conversa em modo `bot`, janela aberta alem da margem.

    Uma conversa que nao existe, ou que nunca recebeu nada (`window_expires_at`
    nulo), nao tem janela.
    """
    if linha is None:
        return False
    expira, modo = linha
    if modo != MODO_DO_BOT or expira is None:
        return False
    return expira - margem > agora


class NotificacaoPelaResposta:
    """`notificar(tenant_id, notificacao, chave) -> desfecho`, pela `agent_replies`.

    Uma ligacao `kamba_app` por notificacao, aberta e fechada aqui, pela razao
    da `SaidaPorEvento`: o `tenant_guard` recusa uma segunda transaccao na
    mesma ligacao, e quem chama esta a segurar a sua (o `enviar` do orcamento
    tem a tranca de sessao do pedido).
    """

    __slots__ = ("_abrir", "_relogio", "_margem", "_paragem")

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        *,
        relogio: Callable[[], datetime.datetime] = _agora,
        margem: datetime.timedelta = MARGEM_DA_JANELA,
        paragem: bool = False,
    ) -> None:
        self._abrir = abrir_ligacao
        self._relogio = relogio
        self._margem = margem
        #: KAM-605: o aviso de uma loja com o assistente parado nao convida o cliente a escrever.
        self._paragem = paragem

    def notificar(self, *, tenant_id: str, notificacao: Notificacao, chave: str) -> str:
        agora = self._relogio()
        try:
            ligacao = self._abrir()
        except Exception as erro:  # noqa: BLE001 — a base em baixo nao e uma decisao
            raise NotificacaoIndisponivel("sem ligacao para a resposta") from erro
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(SQL_JANELA_DA_CONVERSA, (tenant_id, notificacao.conversation_id))
                linha = cursor.fetchone()
            if linha is None or linha[1] != MODO_DO_BOT:
                return SEM_TEMPLATE
            estado = {
                "tenant_id": tenant_id,
                "contact_id": notificacao.contact_id,
                "conversation_id": notificacao.conversation_id,
                "thread_id": f"{tenant_id}:{notificacao.contact_id}",
            }
            if janela_aberta(linha, agora, self._margem):
                if notificacao.so_fora_da_janela:
                    raise NotificacaoIndisponivel("a janela abriu entretanto")
                texto, (botoes, lista) = notificacao.texto, notificacao.accao()
                if self._paragem:
                    texto, botoes, lista = loja_parada.adaptar(
                        ligacao, estado, texto, botoes, lista, titulo_do_botao=titulo_do_botao
                    )
                emitir_resposta(
                    ligacao,
                    estado,
                    texto,
                    chave=chave,
                    botoes=botoes,
                    lista=lista,
                    turno_iniciado_em=agora,
                )
                return LIVRE
            if notificacao.so_na_janela:
                return SEM_TEMPLATE
            # O *template* nao leva os botoes da notificacao (`saida._parametros_do_template`):
            # o das mensagens do pedido poe-no o consumidor, do catalogo (KAM-553).
            emitir_resposta(
                ligacao,
                estado,
                notificacao.texto,
                chave=chave,
                turno_iniciado_em=agora,
                template=notificacao.template,
                parametros=notificacao.parametros,
            )
            return TEMPLATE
        except (NotificacaoIndisponivel, RespostaInvalidaError):
            # Uma resposta sem a forma da tabela e defeito de quem chama, e nao
            # uma base em baixo: sobe com o nome dela.
            raise
        except Exception as erro:  # noqa: BLE001 — sobe como ausencia de decisao
            raise NotificacaoIndisponivel("a resposta nao ficou gravada") from erro
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a resposta ja ficou ou ja falhou
                pass


__all__ = [
    "LIVRE",
    "MARGEM_DA_JANELA",
    "MODO_DO_BOT",
    "NotificacaoPelaResposta",
    "SEM_TEMPLATE",
    "SQL_JANELA_DA_CONVERSA",
    "TEMPLATE",
    "janela_aberta",
]
