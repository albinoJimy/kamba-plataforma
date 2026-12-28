"""As duas saidas de uma notificacao por evento (KAM-038, criterios 6 e 7).

Um evento acorda o AGR para dizer uma coisa a alguem, e esse alguem e um de
dois — e as duas notificacoes **nao partilham caminho nenhum**:

| Destinatario | Porta | Canal | Credor da implementacao |
|---|---|---|---|
| cliente | `PortaDeNotificacao` | WhatsApp, pelo Outbound (janela ou *template*) | KAM-015 e KAM-024 |
| dono | `PortaDeAvisoAoDono` | a conversa do proprio dono, e o painel | KAM-434 (`ao_dono.py`) |

## Porque e que sao duas portas e nao uma com um argumento

Porque um aviso ao dono nunca pode sair na conversa de um cliente, nem um *template* chegar ao
dono. Com uma porta so, as duas coisas eram uma condicao dentro de uma funcao; com duas, o aviso
ao dono **nao tem** como chegar a porta do cliente, e ha um teste que lhe poe um espiao e exige
zero chamadas.

O criterio 7 do KAM-038 escolhia para o dono o painel e o e-mail do Chatwoot. Desde o KAM-226 e o
KAM-318 a loja fala com o dono na conversa **dele**, com a janela que ele abriu, e o KAM-434 usa
esse caminho. O e-mail das falhas de canal continua a ser do KAM-115.

## A decisao janela/*template* nao e daqui, e isso esta no criterio

«Notificacao ao cliente com janela aberta e mensagem livre (*service*); com
janela fechada, *template utility* aprovado; sem *template* aprovado → nao envia
e alerta (**decisao do Outbound, KAM-015**)». A tabela do §8.2 vive no
`outbound/decisao.ts`, e duplica-la em Python era ter duas implementacoes da
mesma decisao, uma a divergir — a classe de defeito que o dicionario canonico
existe para evitar.

O que e deste codigo sao duas coisas, e as duas sao verificaveis sem o Outbound:

1. **nenhum caminho manda texto livre com a janela fechada.** A porta recebe
   **sempre** o nome de um *template* ao lado do texto, e uma notificacao sem
   *template* nomeado nao se constroi (`NotificacaoSemTemplateError`). Nao e
   zelo: com o *template* opcional, a janela fechada caia no `sem_template` por
   falta de um campo que quem chama se esqueceu de preencher, e o alerta dizia
   «nao ha *template* aprovado» quando o que havia era um defeito nosso;
2. **o desfecho `sem_template` alerta e levanta.** Nao se engole e, sobretudo,
   **nao se converte em sucesso**: levanta `NotificacaoNaoEntregue` dentro da
   transaccao do consumo, pelo que o `ROLLBACK` leva a marca com ela e a entrega
   vai para a DLQ — visivel e reprocessavel. Contar e seguir deixava uma linha em
   `events_consumed` sem mensagem nenhuma, e no dia em que o KAM-024 aprovasse os
   *templates* a re-entrega dava `duplicado` e o cliente nunca era avisado.
   Achado da revisao adversarial, e era o **unico** caminho que hoje corre.

## A chave de idempotencia, e o que ela compra

`{consumer}:{event_id}:{accao}` — a chave do §6.3, cuja forma o dicionario §3.5
ja fixou. E ela que torna «1 mensagem» uma consequencia e nao uma coincidencia:
o Outbound tem `UNIQUE (tenant_id, idempotency_key)` em `outbound_messages`
(revisao `0010`), pelo que a mesma chave na segunda volta nao enfileira nada.
Sao **duas** accoes e nao uma precisamente para que o aviso ao dono nao seja
engolido como repeticao da notificacao ao cliente.

**E e por isso que a chave nao leva o numero da tentativa.** Uma chave com a
tentativa dentro dava chave nova em cada volta, e com ela uma mensagem nova:
seria o oposto do que o criterio 2 mede.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol

from ..escolhas import Opcao, Pergunta, traduzir
from ..metricas import METRICA_EVT_NOTIFICACOES, MetricasDoAgr
from ..saida import titulo_do_botao
from .desfechos import DESFECHOS_DA_NOTIFICACAO, DESFECHO_QUE_ALERTA
from .envelope import Envelope

#: As duas `accao` da chave `consumer:event_id:accao` (dicionario §3.33).
ACCAO_AO_CLIENTE: Final = "notificar_cliente"
ACCAO_AO_DONO: Final = "notificar_dono"

#: Um aviso ao dono que saiu, e um que ficou por dar (KAM-434). So o primeiro diz que o dono foi
#: avisado.
DESFECHO_DO_DONO: Final = "dono"
DESFECHO_DO_DONO_PENDENTE: Final = "dono_pendente"
DESFECHOS_DO_DONO: Final = (DESFECHO_DO_DONO, DESFECHO_DO_DONO_PENDENTE)


class NotificacaoSemTemplateError(ValueError):
    """Uma notificacao ao cliente sem *template* nomeado.

    Defeito de quem chama e **nao** um `sem_template`: o `sem_template` e «o
    catalogo nao tem este *template* aprovado», que e uma informacao de negocio,
    e confundir os dois fazia o alerta do criterio 6 disparar por um campo
    esquecido. Ver a *docstring* do modulo.
    """


class NotificacaoNaoEntregue(RuntimeError):
    """A mensagem **nao saiu**, e nao vai sair por esperar (criterio 6).

    E o `sem_template`: a janela esta fechada e o catalogo nao tem *template
    utility* aprovado para este tipo. Levanta **dentro** da transaccao do
    consumo, e isso e a correccao que a revisao adversarial obrigou.

    A primeira versao contava o `sem_template` e seguia. O efeito devolvia
    normalmente, a transaccao confirmava, e o desfecho era `aplicado` — **uma
    linha em `events_consumed` e zero mensagens**. No dia em que o KAM-024
    aprovasse os *templates*, as re-entregas desses eventos davam `duplicado` e
    o cliente **nunca** era avisado. E era o unico caminho que hoje corre,
    porque a porta por omissao devolve sempre `sem_template`.

    Levantando, o `ROLLBACK` leva a marca com ela e a entrega vai para a DLQ com
    o motivo `sem_template` — visivel, alertada e **reprocessavel**. Que e o
    unico desfecho honesto de «nao envia e alerta» sobre uma mensagem que ainda
    tem de sair.
    """


class NotificacaoIndisponivel(RuntimeError):
    """A porta nao conseguiu decidir nem enfileirar.

    Distinta de `sem_template`: aquilo e uma decisao tomada, isto e a ausencia
    de decisao. Sobe, e a entrega e tentada outra vez — porque um Outbound em
    baixo passa, e um *template* que nao existe nao.
    """


@dataclass(frozen=True, slots=True)
class Notificacao:
    """O que se diz, a quem, e com que *template* se a janela estiver fechada.

    `texto` e o conteudo de uma mensagem livre e `template` e o nome do
    *template utility* aprovado que o substitui com a janela fechada. Os dois
    sao obrigatorios, pela razao (1) da *docstring* do modulo.

    **Nao ha aqui `tenant_id` nem telefone.** O `tenant_id` vai a parte, do
    envelope validado; o telefone nunca passa por aqui — «a resolucao de
    destinatario e do Outbound» (Detalhes Tecnicos do bloco), e o que se passa e
    o `contact_id`.
    """

    contact_id: str
    conversation_id: str
    texto: str
    template: str
    #: Os **valores** dos parametros do *template*, pela ordem (KAM-221). Ja
    #: resolvidos por quem notifica: quem envia nao resolve nada.
    parametros: tuple[str, ...] = ()
    #: Os botoes da mensagem livre, por identificador (KAM-226: o «Aceito» da
    #: proposta). **So no texto livre**: o *template* da janela fechada nao os
    #: leva, e quem envia o *template* deixa-os cair.
    botoes: tuple[str, ...] = ()
    #: KAM-458: as opcoes que o cliente pode escolher, com o rotulo e o detalhe. Saem pelo tradutor
    #: de escolhas, em botoes ou em lista, e ficam na `agent_replies` como as de um turno: uma
    #: resposta escrita volta a elas. So no texto livre, como os `botoes`.
    opcoes: tuple[Opcao, ...] = ()
    #: A opcao cria, cancela ou paga: pergunta-se mesmo que seja so uma.
    efeito: bool = False
    #: KAM-318: o texto nao tem *template* que o substitua (as instrucoes da
    #: cobranca manual). Com a janela fechada nao sai: e o `sem_template`.
    so_na_janela: bool = False
    #: KAM-553: o contrario. Com a janela aberta ha outra coisa a fazer (passar a conversa a um
    #: colega), e uma janela que abriu entretanto repete a entrega em vez de mandar este texto.
    so_fora_da_janela: bool = False

    def __post_init__(self) -> None:
        if not self.template:
            raise NotificacaoSemTemplateError(
                "uma notificacao ao cliente nomeia sempre o *template utility* que "
                "a substitui com a janela fechada (criterio 6)"
            )
        if self.botoes and self.opcoes:
            raise ValueError("uma notificacao leva `botoes` ou `opcoes`, e nao os dois")
        self.accao()

    def accao(self) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
        """`(botoes, lista)` da mensagem livre, pelo tradutor (KAM-458)."""
        opcoes = self.opcoes or tuple(Opcao(b, titulo_do_botao(b)) for b in self.botoes)
        # Um botao de titulo fixo e sempre uma accao que se oferece, e nao uma pergunta de uma opcao.
        return traduzir(Pergunta("notificacao", efeito=self.efeito or bool(self.botoes)), opcoes)


class PortaDeNotificacao(Protocol):
    """O Outbound, visto de um consumidor de eventos (KAM-015).

    **Outra forma que a `PortaDeSaida` do grafo**, e de proposito: aquela recebe
    o estado do turno e enfileira um texto, porque o que a chama e o no `send`
    com uma resposta composta; esta recebe uma `Notificacao` com *template* ao
    lado, porque uma notificacao por evento pode encontrar a janela fechada — o
    que uma resposta a uma mensagem do cliente, por construcao, nao pode.

    Devolve um dos tres primeiros `DESFECHOS_DA_NOTIFICACAO`. Levanta
    `NotificacaoIndisponivel` se nao conseguir decidir.
    """

    def notificar(
        self,
        *,
        tenant_id: str,
        notificacao: Notificacao,
        chave: str,
    ) -> str: ...


class PortaDeAvisoAoDono(Protocol):
    """O aviso ao dono (KAM-434, `ao_dono.AvisosAoDono`).

    **Nao tem `contact_id` nem `conversation_id` de cliente, e e isso que a
    torna segura**: sem campos de conversa, nao ha por onde esta porta cair no
    canal do cliente.
    """

    def guardar(self, *, consumidor: str, envelope: Envelope) -> None:
        """Deixa o aviso por dar, em transaccao propria, antes de o evento se consumir."""
        ...

    def avisar(self, *, bd: Any, tenant_id: str, tentativa: int) -> tuple[str, int]:
        """Da o que estiver por dar, na transaccao do consumo: o desfecho, e quantos avisos.

        Levanta `Adiar` se for melhor esperar pelos seguintes.
        """
        ...


class OutboundPorLigar:
    """A porta do cliente, por ligar. KAM-015 entrega o Outbound.

    **Devolve `sem_template` e nao levanta**, e isso nao e uma falha a fingir: e
    o estado do sistema hoje. O catalogo de *templates* aprovados e o KAM-024 e
    nao existe, pelo que **nenhum** *template utility* esta aprovado — e o que o
    criterio 6 manda fazer nesse caso e exactamente nao enviar e alertar.

    Levantar aqui era pior em dois sentidos: fazia a entrega ser tentada seis
    vezes e acabar na DLQ, enchendo-a de eventos que nao tem defeito nenhum; e
    escondia o unico desfecho que o sistema sabe produzir hoje atras de um erro
    de infraestrutura.
    """

    __slots__ = ()

    def notificar(
        self, *, tenant_id: str, notificacao: Notificacao, chave: str
    ) -> str:
        return DESFECHO_QUE_ALERTA


class HndPorLigar:
    """A porta do dono com a `KAMBA_AVISOS_AO_DONO` desligada: o dono nao e avisado, e nada se conta.

    **Nao levanta**: o evento repetia-se seis vezes e caia na DLQ por uma flag desligada.
    """

    __slots__ = ()

    def guardar(self, *, consumidor: str, envelope: Envelope) -> None:
        return None

    def avisar(self, *, bd: Any, tenant_id: str, tentativa: int) -> tuple[str, int]:
        return DESFECHO_DO_DONO_PENDENTE, 0


def chave_da_accao(consumidor: str, event_id: str, accao: str, supressoes: int = 0) -> str:
    """`{consumer}:{event_id}:{accao}` — a chave do §6.3.

    KAM-475: um aviso que o guarda do envio calou ja gastou a chave dele. O envio seguinte leva
    `:volta-{supressoes}`, e continua a sair uma vez so.

    Funcao e nao f-string em quem chama, pela razao do `chave_de_envio` do
    KAM-025: um formato que o dicionario fixa tem **um** dono, e escrever o
    separador a segunda vez era deixa-los divergir.
    """
    if accao not in (ACCAO_AO_CLIENTE, ACCAO_AO_DONO):
        raise ValueError(f"accao desconhecida: {accao!r}")
    chave = f"{consumidor}:{event_id}:{accao}"
    return f"{chave}:volta-{supressoes}" if supressoes else chave


class Notificador:
    """As duas saidas, com o contador e o alerta. Sem estado de negocio.

    `metricas` e `aviso` sao opcionais pela mesma razao do `ServicoDeHandoff`:
    um duplo escrito a pressa para poder construir o objecto e um duplo que
    mente.
    """

    __slots__ = ("_cliente", "_dono", "_metricas", "_aviso")

    def __init__(
        self,
        cliente: PortaDeNotificacao | None = None,
        dono: PortaDeAvisoAoDono | None = None,
        metricas: MetricasDoAgr | None = None,
        aviso=None,
    ) -> None:
        self._cliente = OutboundPorLigar() if cliente is None else cliente
        self._dono = HndPorLigar() if dono is None else dono
        self._metricas = metricas
        self._aviso = aviso

    def ao_cliente(
        self,
        *,
        consumidor: str,
        event_id: str,
        tenant_id: str,
        notificacao: Notificacao,
        supressoes: int = 0,
    ) -> str:
        """Notifica o cliente pelo Outbound. Devolve o desfecho e alerta se preciso."""
        desfecho = self._cliente.notificar(
            tenant_id=tenant_id,
            notificacao=notificacao,
            chave=chave_da_accao(consumidor, event_id, ACCAO_AO_CLIENTE, supressoes),
        )
        if desfecho not in DESFECHOS_DA_NOTIFICACAO or desfecho in DESFECHOS_DO_DONO:
            # Uma porta que devolva outra coisa e uma porta que nao satisfaz o
            # contrato, e deixar passar punha uma etiqueta fora da lista fechada
            # a levantar `EtiquetaInvalida` **dentro** do consumo — isto e, um
            # evento na DLQ por um defeito de quem implementou a porta.
            raise NotificacaoIndisponivel(
                f"a porta devolveu um desfecho que nao e de cliente: {desfecho!r}"
            )
        self._contar(desfecho)
        if desfecho == DESFECHO_QUE_ALERTA:
            self._alertar(desfecho)
            # **Conta, alerta, e levanta.** A ordem importa: o contador e o
            # alerta sao o que o criterio 6 pede («nao envia e alerta»), e
            # medem-se mesmo que ninguem apanhe a excepcao. O levantar e o que
            # impede a marca sem efeito — ver `NotificacaoNaoEntregue`.
            raise NotificacaoNaoEntregue(DESFECHO_QUE_ALERTA)
        return desfecho

    def registar_para_o_dono(self, *, consumidor: str, envelope: Envelope) -> None:
        self._dono.guardar(consumidor=consumidor, envelope=envelope)

    def ao_dono(self, *, bd: Any, tenant_id: str, tentativa: int) -> str:
        """Avisa o dono, e conta so o que saiu. **Nunca toca na porta do cliente.**"""
        desfecho, quantos = self._dono.avisar(bd=bd, tenant_id=tenant_id, tentativa=tentativa)
        for _ in range(quantos):
            self._contar(desfecho)
        return desfecho

    def _contar(self, desfecho: str) -> None:
        if self._metricas is not None:
            self._metricas.contar(METRICA_EVT_NOTIFICACOES, desfecho)

    def _alertar(self, desfecho: str) -> None:
        if self._aviso is not None:
            self._aviso("evt_notificacao", desfecho)
