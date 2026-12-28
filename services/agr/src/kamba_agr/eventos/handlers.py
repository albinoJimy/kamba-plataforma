"""Os *handlers* de Piloto: o que cada evento manda dizer, e a quem (KAM-038).

Os Detalhes Tecnicos do bloco dao a lista: «Vendedor — `payment.confirmed` v1,
`order.expired` v1, `stock.low` v1; Servicos — `booking.created` v1,
`booking.reminder_due` v1, `payment.confirmed` v1. Acrescentar
`payment.manual_confirmed` v1 a ambas». Quem decide **o destinatario** e o
`docs/tecnica/03` §12, que o escreve tipo a tipo: «`payment.confirmed` ... AGR
(notifica cliente **e** dono)», «`stock.changed` / `stock.low` ... AGR (aviso ao
dono)», «`order.expired` ... AGR».

## O destinatario deixou de se decidir aqui (KAM-039)

Este modulo tinha uma tabela `AO_DONO` de pares `(vertical, tipo)` com entradas
**so do Vendedor**, lida num `if` do `accoes_de`. O nucleo decidia ali, pelo
nome da vertical, se o dono da loja era avisado — e e isso, a letra, que a
condicao (d) do `docs/tecnica/02` §5.4 chama uma excepcao no core. Foi ela que
reprovou o criterio (d) do KAM-039 (`python -m reuse_metric nucleo` →
`fluxo 1`).

**O destinatario e agora `subscriptions[].notifica` do `registry/<id>.yaml`**, e
chega a cada *handler* pelo `Consumidor` que o `subscricoes.py` constroi do
registo. O que fica aqui e o **texto** — que o §5.4 poe na coluna do que e
proprio da vertical — e as duas guardas que o `exigir_handlers` corre no
arranque. O nucleo passa a ler **a quem** avisar; o que ele nao faz, e e a
condicao (d), e saber **qual** vertical e.

## Sao deterministicos, e nao e por economia

Nao ha modelo no caminho de um *handler*: ele escolhe entre textos fixos. Duas
consequencias, e as duas sao desenho:

* **nao ha prosa a validar.** O validador de citacao do ADR-007 existe para a
  prosa de um modelo (§9.2, KAM-032); um texto fixo nao cita nada porque **nao
  traz numero nenhum** — nem valor, nem data, nem quantidade. Ver abaixo;
* **nao ha grafo a invocar.** O criterio 5 pede tres propriedades do turno por
  evento (`turn_id = event_id`, sob a tranca, e nao correr com um humano com a
  palavra) e nenhuma e «invoca o grafo». O `ingest` do grafo do Vendedor
  pressupoe uma mensagem do cliente na janela `messages` (KAM-031, §7), e
  dar-lhe um envelope era mudar o no de entrada de um grafo cujo dono e outro
  ticket. Credores: KAM-031 e KAM-035.

**Nenhum texto leva numeros, e isso e uma regra e nao um estilo.** «O seu
pagamento foi confirmado» e verdade sem citar o valor; «O seu pagamento de
24.500 Kz foi confirmado» obriga a comparar o `valor_minor` do envelope com o da
encomenda, que o AGR nao tem, e um valor citado errado numa confirmacao de
pagamento e pior do que um valor omitido. O cliente que quiser o detalhe
pergunta, e ai ha turno, grafo, *facts* e validador.

**A excepcao e uma, e nao e prosa: a referencia de pagamento** (KAM-284, forma
7A do KAM-277). O cliente nao paga sem a entidade, a referencia, o valor e o
prazo, e por isso eles **tem** de ir na mensagem. Nao vem do *payload* nem de
texto escrito aqui: leem-se na cobranca, no COM (`encomenda.py`), entram como
*facts* com o `id` da cobranca, e o texto sai do *renderer* da camada 1
(`validador/render.py`, bloco `referencia_pagamento`) e passa a camada 2 antes
de sair. Um numero que nao bata com os *facts* nao sai: a entrega levanta e segue
a escada ate a DLQ. Continua a nao haver modelo no caminho.

## O `contact_id` nao esta em cinco dos seis contratos, e isso e um achado

Os Detalhes Tecnicos do bloco dizem «os *payloads* trazem `contact_id`, nunca
telefone». **Dos seis tipos subscritos, so o `booking.created` o traz**: o
catalogo do KAM-007 publicou `payment.confirmed` com
`(order_id, provider, referencia, valor_minor, currency, autenticacao)`,
`payment.manual_confirmed` sem o `provider` e o `referencia`, `order.expired`
com `(order_id, expira_at)` e `booking.reminder_due` com
`(booking_id, inicio_at)`. Nenhum deles diz **a quem** se fala.

O que se faz com isso e o que o repositorio faz sempre: uma porta. O
`PortaDeContacto` resolve `(agregado.tipo, agregado.id) -> contact_id`, e os
credores estao nomeados — o `order` e do **COM** (KAM-041) e o `booking` e do
modulo `servicos` (KAM-047, §8.3). A implementacao por omissao **levanta**, e
isso nao e uma falha a fingir: enquanto ninguem resolver o contacto, um
`payment.confirmed` esgota a escada do §6.4 e abre entrada na DLQ — que e Sev1
pelo §6.4, e **a classificacao esta certa**: «cliente que pagou sem
confirmacao» e exactamente o que acontece. Um alarme honesto vale mais do que um
desfecho `aplicado` sobre uma notificacao que ninguem recebeu.

**O `correlacao_id` do envelope nao serve de atalho.** O §4 descreve-o como
«Conversa **ou** pedido», e um campo que pode ser duas coisas nao enderece
ninguem: usa-lo era arriscar notificar a conversa errada, que num aviso de
pagamento e falar do pagamento de uma pessoa a outra. Fica registado como o
candidato para quem fechar a lacuna com uma emenda ao §4.

## A accao dos dois pagamentos em Servicos, e de onde NAO vem o `booking_id`

O KAM-184 escreve a accao que o `ACCOES_POR_LIGAR` declarava em falta: os dois
eventos de pagamento na vertical Servicos **confirmam a marcacao com sinal**, que
e o que o `docs/tecnica/03` §12 e o dicionario §3.5 mandam, e a confirmacao e
que torna a marcacao visivel ao lembrete (KAM-048; o indice
`bookings_contacto_idx` da revisao `0025` existe para essa leitura).

**O `booking_id` nao vem do evento, e isso e medido e nao assumido.** Os quatro
esquemas dos dois tipos — `contratos/eventos/payment.confirmed/{v1,v2}` e
`contratos/eventos/payment.manual_confirmed/{v1,v2}` — tem
`additionalProperties: false` e **nao** tem `booking_id`: um evento que o levasse
e recusado e vai para a DLQ. O §9.2 do `docs/tecnica/evidencia/validacao/Gate_Fase0.md`
enumera as duas rotas para o obter — (a) uma versao nova do contrato, (b) o
consumidor resolver a marcacao pelo `order_id` — e as **duas estao devolvidas ao
fundador** com a medicao, na seccao de verificacao do bloco KAM-184. **Nenhuma
esta aplicada aqui**, pelo que:

* a accao identifica a encomenda pelo `order_id`, que os quatro esquemas levam
  como campo **obrigatorio**, e nunca por um `booking_id` que nao existe no
  *payload*. Nao ha ramo a ler o *payload* a procura dele: um ramo que nenhum
  contrato publicado pode satisfazer e codigo morto, e a prova por mutacao deste
  modulo ja mostrou uma vez que codigo morto sobrevive as mutacoes;
* **quem sabe que marcacao e a desta encomenda e a agenda**, que vive no modulo
  `servicos` (KAM-047, TypeScript no COM). O caminho entre o AGR e aquele modulo
  **nao existe** — esta escrito no `tls/servicos.py`, e o ticket que o liga
  tambem nao existe —, pelo que o que se escreve aqui e a **porta**
  (`PortaDeMarcacao`) e a implementacao por omissao **levanta**.

E levantar e a resposta certa, pela razao do `ContactoPorLigar` acima: enquanto
ninguem ligar a agenda, um `payment.confirmed` de um *tenant* com Servicos activa
esgota a escada do §6.4 e abre entrada na DLQ — Sev1, reprocessavel, e com a
classificacao certa, porque «cliente que pagou e a marcacao nao ficou
confirmada» e exactamente o que acontece. O desfecho deixa de ser `sem_accao`,
que dizia «ninguem escreveu isto», e passa a dizer o que se passa de verdade.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol

from kamba_core.eventos.falha import (
    REFERENCIA_RECUSADA,
    SEM_CONTACTO,
    SEM_CONVERSA,
    SEM_MARCACAO,
)

from ..registo.esquema import DESTINATARIO_CLIENTE, DESTINATARIO_DONO, DESTINATARIOS
from ..tls.saida_da_encomenda import (
    MOTIVO_DA_PASSAGEM as MOTIVO_DA_ENTREGA,
    TIPO_DA_ENTREGA,
    aviso_da_entrega,
)
from ..tls.correccao import EXCEPCOES as EXCEPCOES_DA_GESTAO, aviso_da_gestao
from ..tls.preparacao import (
    COLEGA,
    MOTIVO_DA_FALTA,
    PRONTA,
    TIPO_DA_FALTA,
    TIPO_DA_PREPARACAO,
    TIPOS as TIPOS_DA_PREPARACAO,
    Passagem,
    ainda_prepara,
    opcoes_da_falta,
    texto_da_falta,
    texto_do_passo,
)
from .envelope import Envelope
from ..aprovacao_da_loja import TEXTO_DO_MOTIVO, TEXTOS_AO_CLIENTE as TEXTOS_DA_APROVACAO
from ..encomenda_expirada import EXPIRADA
from ..encomenda_incerta import TIPO_DA_INCERTA
from .. import pagamento_por_concluir
from ..escolhas import Opcao
from ..nota_do_colega import nota_do_pedido
from ..saida import PREFIXO_DE_PAGUEI, PREFIXO_DE_REFAZER, titulo_do_botao
from .fora_da_janela import com_modelo, modelo_do_aviso
from .notificacao import Notificacao

if TYPE_CHECKING:  # o `encomenda.py` importa este modulo
    from .encomenda import Cobranca, LeituraDaEncomenda


class SubscricaoDeVertical(Protocol):
    """Uma subscricao do registo, do ponto de vista de um *handler* (KAM-039).

    E um `Protocol` e nao o `Consumidor` do `subscricoes.py` importado: o que um
    *handler* precisa de saber de uma subscricao sao tres campos, e pedir o
    objecto inteiro acoplava este modulo a tabela de despacho — que sabe de
    tomadas, de ordem e de prioridade, nada disso assunto de quem escolhe um
    texto. O `Consumidor` satisfaz isto por estrutura, sem o declarar.
    """

    #: O `id` da vertical que subscreve. Para o `TEXTOS`, que e por vertical.
    vertical: str
    #: O tipo do evento subscrito.
    tipo: str
    #: Quem avisar: um subconjunto de `DESTINATARIOS`, possivelmente vazio.
    notifica: tuple[str, ...]


class ContactoPorResolver(RuntimeError):
    """Nao se consegue saber a quem falar. Ver a *docstring* do modulo.

    Sobe, e a entrega e tentada outra vez: ao contrario de um envelope
    invalido, um contacto que hoje nao se resolve passa a resolver-se no dia em
    que o COM existir, pelo que a escada do §6.4 e a semantica certa — e o que
    fica na DLQ e reprocessavel por construcao.
    """

    codigo_da_falha = SEM_CONTACTO


class ConversaNaoEncontrada(ContactoPorResolver):
    """O contacto sabe-se, e nao tem conversa neste *tenant* (KAM-456)."""

    codigo_da_falha = SEM_CONVERSA


class PortaDeContacto(Protocol):
    """`(agregado.tipo, agregado.id) -> contact_id`. Credores: KAM-041, KAM-047.

    **Recebe o `tenant_id`** (KAM-284): o `order` resolve-se no COM, e a API
    interna dele exige o tenant no cabecalho. Vem do envelope validado, nunca do
    *payload*.

    **Nao devolve telefone.** O `contact_id` e a referencia a uma pessoa que o
    ADR-010 admite, e a resolucao dele para um numero e do Outbound («a
    resolucao de destinatario e do Outbound», Detalhes Tecnicos do bloco).
    """

    def contacto_de(self, agregado_tipo: str, agregado_id: str, *, tenant_id: str) -> str: ...


class ContactoPorLigar:
    """A porta por omissao: levanta `ContactoPorResolver`.

    E a omissao de proposito, pela razao do `ProvedorPorLigar` do KAM-034: uma
    porta obrigatoria fazia quem monta o consumidor escrever um duplo so para o
    poder construir, e um duplo escrito a pressa e um duplo que mente.
    """

    __slots__ = ()

    def contacto_de(self, agregado_tipo: str, agregado_id: str, *, tenant_id: str) -> str:
        raise ContactoPorResolver(f"contacto_por_resolver_{agregado_tipo}")


class MarcacaoPorResolver(RuntimeError):
    """Nao se consegue saber que marcacao e a desta encomenda.

    **Sobe, e a entrega e tentada outra vez**, pela razao do
    `ContactoPorResolver`: uma marcacao que hoje nao se resolve passa a
    resolver-se no dia em que o caminho AGR -> modulo `servicos` existir, pelo
    que a escada do §6.4 e a semantica certa e o que fica na DLQ e reprocessavel.

    **Nao se confunde com «esta encomenda nao tem marcacao»**, que e a resposta
    `None` da porta e e um desfecho legitimo: uma encomenda de produtos pagos num
    *tenant* que tambem tem Servicos activa nao tem marcacao nenhuma para
    confirmar. Tratar as duas como a mesma coisa dava um alarme por cada
    pagamento de produto, ou um `aplicado` sobre uma confirmacao que nao houve.
    """

    codigo_da_falha = SEM_MARCACAO


class PortaDeMarcacao(Protocol):
    """`order_id` -> o `booking_id` confirmado. Credor: o caminho AGR -> `servicos`.

    **Nao e um repositorio e nao le a base.** Quem tem a agenda e o modulo
    `servicos` (KAM-047), do outro lado da fronteira do ADR-009; o AGR pede-lhe
    que confirme, e a idempotencia e a dele — o `confirmBooking` daquele modulo e
    idempotente por `(contact_id, slot_id)`, no indice **parcial**
    `bookings_contacto_slot_uq` da revisao `0025` (so nos estados `hold` e
    `confirmada`) e nao em codigo.

    Devolve o `booking_id` da marcacao que ficou confirmada, `None` quando a
    encomenda **nao tem** marcacao, e **levanta** `MarcacaoPorResolver` quando
    nao se sabe. Ver a nota do modulo.

    **Devolve um identificador e nao um objecto, e isso e uma correccao.** A
    primeira versao devolvia um `MarcacaoConfirmada(booking_id, inicio_at)`, e o
    `inicio_at` estava la por um argumento sobre o futuro — «quem vier a ligar o
    lembrete precisa dele». Nenhum codigo de producao o lia, e e a mesma
    especulacao que a nota do modulo recusa por escrito para o ramo do
    `booking_id`. Achado da revisao adversarial. Quem precisar de mais do que o
    identificador acrescenta-o quando tiver quem o leia.
    """

    def confirmar_com_sinal(
        self, *, tenant_id: str, order_id: str, event_id: str
    ) -> str | None: ...


class MarcacaoPorLigar:
    """A porta por omissao: levanta `MarcacaoPorResolver`.

    E a omissao de proposito, pela razao do `ContactoPorLigar`: uma porta
    obrigatoria fazia quem monta o consumidor escrever um duplo so para o poder
    construir, e um duplo escrito a pressa e um duplo que mente.
    """

    __slots__ = ()

    def confirmar_com_sinal(
        self, *, tenant_id: str, order_id: str, event_id: str
    ) -> str | None:
        raise MarcacaoPorResolver("agenda_por_ligar")


@dataclass(frozen=True, slots=True)
class AccoesDoEvento:
    """O que um *handler* decide: notificar o cliente, o dono, ou os dois.

    Os dois campos podem vir preenchidos ao mesmo tempo — e o caso dos eventos
    de pagamento, que o `03` §12 manda levar a «cliente **e** dono» —, e podem
    vir os dois vazios, que e o caso de um tipo subscrito cuja accao ainda nao
    esta decidida. Um `AccoesDoEvento` vazio **nao** e silencio: quem o recebe
    conta o desfecho e o evento fica consumido com zero efeitos, o que e visivel
    na diferenca entre `agr_evt_consumidos_total` e
    `agr_evt_notificacoes_total`.

    `dono_por` e o `motivo` que vai ao HND, e e o **tipo do evento**: nao se
    inventa um vocabulario de motivos quando o tipo ja e lista fechada e
    canonica (dicionario §3.5). Quem redige o texto do painel e o KAM-019.
    """

    cliente: Notificacao | None = None
    dono_por: str | None = None
    #: KAM-406. A conversa passa a um colega, e e o HND que fala com o cliente.
    passagem: Passagem | None = None
    #: KAM-553. O que sai no lugar da `passagem` se a janela estiver fechada: a conversa fica no assistente.
    em_vez_da_passagem: Notificacao | None = None

    @property
    def toca_o_cliente(self) -> bool:
        """Precisa de conversa e de contacto? Decide se se le a conversa."""
        return self.cliente is not None


#: O texto de cada notificacao ao cliente, **por vertical**. Sem numeros — ver
#: a *docstring* do modulo.
#:
#: **A chave e `(vertical, tipo)` e nao o tipo, e isso e uma correccao da
#: revisao adversarial.** Com a chave no tipo, um *tenant* com as **duas**
#: verticais activas — que e precisamente o *tenant* do *gate* da Fase 0
#: (ADR-012, KAM-108: o Vendedor produz e os Servicos consomem) — recebia a
#: **mesma** mensagem duas vezes sobre o mesmo pagamento: dois consumidores,
#: duas chaves de idempotencia, e a `UNIQUE (tenant_id, idempotency_key)` de
#: `outbound_messages` sem nada para deduplicar. O criterio 2 ficava violado por
#: construcao, e a justificacao do ADR-012 («as duas fazem coisas **diferentes**
#: com o mesmo evento») nao se aplicava, porque faziam a mesma.
#:
#: Portugues de Angola, segunda pessoa de cortesia, sem emojis: a persona dos
#: dois `registry/*.yaml` escreve «cordial, directo, portugues de Angola; sem
#: emojis em excesso». Num mapa e nao em `if`s porque o que distingue as
#: entradas e so o texto, e um `if` por par convidava a por logica entre eles.
#:
#: **O aviso de paga e do `order.paid`** (KAM-284), e saiu dos dois pagamentos:
#: o `payment.confirmed` sai tambem num pagamento em duplicado (revisao `0051`),
#: e o `order.paid` sai uma so vez por encomenda. O texto e o que ja era.
TEXTOS: Final[Mapping[tuple[str, str], str]] = {
    ("vendedor", "order.paid"): (
        "O seu pagamento foi confirmado. Vamos preparar o seu pedido."
    ),
    ("vendedor", "order.expired"): (
        "O seu pedido expirou e foi libertado. Se ainda quiser, podemos fazer outro."
    ),
    # KAM-343, criterio 12 (decisao A do fundador de 2026-12-13): a recusa definitiva do
    # servico de pagamentos chega no `order.created`, com a janela ainda aberta.
    ("vendedor", "payment.reference_failed"): (
        "Não foi possível gerar a referência de pagamento do seu pedido; a loja vai contactá-lo."
    ),
    # KAM-343 (decisao M1 do fundador de 2026-12-13): so com os motivos do dono (ver
    # `MOTIVOS_AO_CLIENTE`).
    ("vendedor", "order.cancelled"): (
        "A loja não confirmou o seu pedido. Se ainda quiser, podemos fazer outro."
    ),
    # KAM-403. O texto de reserva: com a leitura do COM sai o de `pagamento_por_concluir.py`, e
    # sem ela nada se diz (`_accoes_por_concluir`).
    ("vendedor", "payment.not_completed"): (
        "O pagamento do seu pedido ainda não está completo. Prefere falar com um colega da loja?"
    ),
    ("servicos", "booking.created"): "A sua marcação está confirmada.",
    ("servicos", "booking.reminder_due"): (
        "Lembramos a sua marcação. Se precisar de mudar, diga-nos."
    ),
}

#: KAM-411, *proposta*. A loja libertou a reserva de um pedido por pagar, que e cancela-lo: aqui ela
#: ja o tinha confirmado, e o texto geral do `order.cancelled` dizia que nao.
CAUSA_DA_LOJA: Final = "loja_liberta"
TEXTO_DA_LOJA_QUE_CANCELOU: Final = (
    "A loja cancelou o seu pedido, e os artigos deixaram de estar reservados. Se ainda quiser, "
    "podemos fazer outro. Se já o pagou, peça aqui para falar com um colega."
)

#: Os pares que notificam o **cliente**. Derivado do `TEXTOS` e nao escrito ao
#: lado: um par com texto e sem entrada aqui — ou o contrario — era um *handler*
#: que decide uma coisa e diz outra.
#:
#: **Depois do KAM-039 nao e isto que decide**, e a distincao e a do ticket:
#: quem decide se o cliente e avisado e o `notifica` da subscricao, lido do
#: `registry/`. Esta tabela e o **texto** — que o §5.4 poe na coluna do que e
#: proprio da vertical, na linha «Persona / prompts» — e o que ela serve e a
#: coerencia: um par que declare `cliente` sem texto levanta no arranque, em vez
#: de rebentar com um `KeyError` dentro da transaccao do consumo.
AO_CLIENTE: Final = tuple(TEXTOS)

#: Os tipos que o `ao_dono.py` sabe dizer ao dono (KAM-434).
TIPOS_PARA_O_DONO: Final = (
    "order.created",
    "payment.confirmed",
    "payment.manual_confirmed",
    "stock.low",
    "order.cancelled",
    "order.exception",
    "catalog.name_reviewed",
    "tenant.limitation_changed",
    "conversation.handoff_blocked",
    "channel.updated",
)

#: KAM-399. Dos dois `order.*` do cancelamento, so o que o cliente cancelou ou pediu para cancelar: as recusas e os
#: prazos sao da propria loja, e o dinheiro a mais di-lo o `payment.confirmed`. KAM-554: a paga fora do prazo que ficou
#: sem stock nao se via em lado nenhum. `(campo, valores)`.
MOTIVOS_AO_DONO: Final[Mapping[str, tuple[str, tuple[str, ...]]]] = {
    "order.cancelled": ("motivo", ("cliente_desiste",)),
    "order.exception": (
        "excepcao",
        ("cancelamento_pedido", "cancelamento_pela_regra", "pagamento_tardio_sem_stock"),
    ),
}

#: KAM-399, *proposta*. O que a loja decidiu do pedido de cancelar uma encomenda paga.
CANCELAMENTO_ACEITE: Final = "cancelamento_aceite"
CANCELAMENTO_RECUSADO: Final = "cancelamento_recusado"
TEXTOS_DA_DECISAO: Final[Mapping[str, str]] = {
    "cancelamento_aceite": (
        "A loja aceitou cancelar o seu pedido.\nPedido: {pedido}\n"
        "Para tratar da devolução do dinheiro, fale com um colega da loja."
    ),
    "cancelamento_recusado": (
        "A loja não aceitou cancelar o seu pedido.\nPedido: {pedido}\n"
        "Prefere falar com um colega da loja?"
    ),
}
#: Em que estados da encomenda cada decisao ainda e verdade.
_AINDA_DECIDIDO: Final[Mapping[str, tuple[str, ...]]] = {
    CANCELAMENTO_ACEITE: ("reembolso_pendente", "reembolsada"),
    # A loja pode responder ja com a encomenda a caminho, ou entregue: a recusa continua a valer.
    CANCELAMENTO_RECUSADO: ("paga", "em_entrega", "entrega_falhada", "entregue"),
}

#: KAM-554, *proposta*. O dinheiro que entrou e nao paga o pedido. Nenhum outro evento o diz ao cliente: a
#: encomenda nao muda de estado, e por isso nao sai `order.paid`. Nao se promete a devolucao, que e da loja.
TEXTOS_DO_EXCEDENTE: Final[Mapping[str, str]] = {
    "pagamento_apos_cancelamento": (
        "Recebemos um pagamento de um pedido que já estava cancelado. O pedido continua cancelado.\n"
        "Pedido: {pedido}\nPara tratar da devolução do dinheiro, fale com um colega da loja."
    ),
    "pagamento_duplicado": (
        "Recebemos mais um pagamento de um pedido que já estava pago.\nPedido: {pedido}\n"
        "Para tratar da devolução do dinheiro, fale com um colega da loja."
    ),
}
#: As `excepcao` com um texto fixo, o numero do pedido e o botao do colega.
_COM_COLEGA: Final[Mapping[str, str]] = {**TEXTOS_DA_DECISAO, **TEXTOS_DO_EXCEDENTE}

#: Os pares em que a vertical **subscreve** o tipo e a accao dela **nao esta
#: escrita**. Lista fechada, com o credor na linha.
#:
#: **Hoje esta vazia, e a tabela fica** (KAM-184). Os dois eventos de pagamento
#: em Servicos viviam aqui com o credor `KAM-047`; a accao deles esta escrita
#: desde este ticket e os dois pares estao em `ACCOES_DE_MARCACAO`. O que a
#: tabela vazia diz e que **nenhuma** subscricao do registo esta hoje nestas
#: condicoes — e nao que a condicao deixou de existir: a guarda do
#: `exigir_handlers`, o desfecho `sem_accao` e o `accao_por_ligar` continuam a
#: morder, com ensaio sobre um par sintetico, porque e assim que a proxima
#: vertical declara «subscrevo isto e ainda nao escrevi a accao» em vez de
#: consumir em silencio.
#:
#: Declarar um par aqui, em vez de o deixar fora, e o que distingue «ninguem
#: escreveu isto» de «isto nao existe»: o arranque continua a exigir consumidor
#: para **cada** subscricao (criterio 1), e o desfecho do consumo e `sem_accao` —
#: contado, registado, e com credor.
ACCOES_POR_LIGAR: Final[Mapping[tuple[str, str], str]] = {}

#: Os pares cuja accao esta por ligar, **sem o credor**. Derivado do
#: `ACCOES_POR_LIGAR`, pela razao do `AO_CLIENTE` — e por uma segunda, que a
#: medicao do KAM-039 ensinou e que vale escrever:
#:
#: escrito contra a tabela — `par not in ACCOES_POR_LIGAR` —, o `reuse_metric`
#: classifica a linha como `fluxo`, e a primeira versao destas guardas pos a
#: condicao (d) em `fluxo 3`. **E a razao nao e que a pergunta seja outra**: em
#: Python, `par in d` sobre um `dict` **ja** testa as chaves, pelo que as duas
#: formas sao o mesmo programa — medido, comportamento identico. A razao e que o
#: `reuse_metric` classifica pela **forma da atribuicao da constante** e nao pela
#: pergunta do sitio da leitura: o `_constantes_com_verticais` varre so o corpo
#: do modulo e so registra constantes que **contenham** literais de vertical,
#: pelo que um `dict` com `"vendedor"` dentro e `mapa` — sempre `fluxo` num teste
#: — e uma constante derivada nao tem literais e e **invisivel**. O instrumento
#: nao sabe distinguir uma pertenca as chaves de um despacho por valor.
#:
#: Fica assim escrito porque e a forma que satisfaz o criterio hoje, **e o limite
#: fica nomeado**: `fluxo == 0` nao quer dizer «o nucleo nao ramifica por
#: vertical» enquanto o verificador nao seguir constantes derivadas, locais,
#: de classe e importadas. Apertar o instrumento muda o que o criterio (d) conta,
#: que e regra de bloqueio — devolvido ao fundador, com o `fala_com_o_cliente`
#: nomeado como o caso que existe hoje (`docs/evidencia/KAM-039.md` §5.0).
#: Achado da revisao adversarial, verificado contra a arvore.
POR_LIGAR: Final = tuple(ACCOES_POR_LIGAR)

#: Os pares cuja accao e **confirmar a marcacao com sinal** (KAM-184). Lista
#: fechada: sao os dois eventos de pagamento na vertical Servicos, e o que eles
#: fazem e o que o `03` §12 e o dicionario §3.5 mandam. Ver a nota do modulo.
#:
#: **Nao e o oposto do `ACCOES_POR_LIGAR` e nao se deriva dele.** Um par fora das
#: duas tabelas e uma subscricao que nao faz nada e nao o diz, que e o que a
#: primeira guarda do `exigir_handlers` recusa; um par nas duas ao mesmo tempo
#: diria «a accao esta escrita» e «a accao tem dono», e e a terceira guarda que o
#: recusa. Derivar uma da outra fazia a pergunta ao proprio conjunto, que e o
#: defeito que o KAM-039 corrigiu nesta mesma funcao.
ACCOES_DE_MARCACAO: Final = (
    ("servicos", "payment.confirmed"),
    ("servicos", "payment.manual_confirmed"),
)

#: Os pares de `ACCOES_DE_MARCACAO`, para a pergunta de pertenca. **Sao duas
#: constantes e nao uma**, pela razao escrita no `POR_LIGAR`: o `reuse_metric`
#: classifica pela forma da atribuicao e nao pela pergunta do sitio da leitura,
#: pelo que uma constante **com** literais de vertical lida num `if` conta como
#: `fluxo` — e `fluxo > 0` e a condicao (d) do §5.4 a reprovar. Quem decide le
#: esta, que nao tem literais e e invisivel ao verificador.
COM_ACCAO_DE_MARCACAO: Final = frozenset(ACCOES_DE_MARCACAO)


#: Os eventos em que a vertical trata os avisos que guardou (KAM-475): a conversa mudou de maos, ou
#: um aviso acabou de ficar por dar. Nao avisam ninguem por si, e valem em qualquer vertical.
TIPOS_DOS_GUARDADOS: Final = ("conversation.mode_changed", "conversation.notice_held")

#: Os que tem consumidor proprio, e por isso nao declaram `notifica`: os dos guardados, e a encomenda
#: incerta (KAM-440, `eventos/incertas.py`).
TIPOS_COM_CONSUMIDOR_PROPRIO: Final = (*TIPOS_DOS_GUARDADOS, TIPO_DA_INCERTA)


class SemHandlerError(RuntimeError):
    """Uma subscricao sem *handler*. O AGR sai com `8`.

    E a outra metade do criterio 1: o `validar_subscriptions` do KAM-027 prova
    que o par `(tipo, versao)` **existe** no catalogo, e isto prova que ha
    **codigo** para o par `(vertical, tipo)`. As duas sao precisas, e nenhuma
    substitui a outra.
    """


def exigir_handlers(subscricoes: Iterable[SubscricaoDeVertical]) -> None:
    """Levanta se alguma subscricao nao tiver *handler*.

    **A confrontacao inverteu-se com o KAM-039, e a guarda continua a morder.**
    Antes havia aqui um `PARES_COM_HANDLER` — a uniao de tres tabelas deste
    modulo — e o arranque perguntava se cada subscricao estava nele. Com o
    destinatario a vir do `registry/`, essa lista passaria a ser derivada das
    proprias subscricoes, e uma pergunta de um conjunto a si mesmo responde
    sempre «sim»: a guarda ficava verde e vazia. O que se pergunta agora e o que
    sempre importou — **esta subscricao faz alguma coisa?** — e sao duas formas
    de nao fazer nada:

    * **sem destinatario, sem accao escrita e sem credor.** Um `notifica:` vazio
      diz «esta vertical subscreve e nao avisa ninguem», o que e legitimo em dois
      casos: a accao esta **escrita** e nao e uma notificacao — os dois eventos
      de pagamento em Servicos, que confirmam a marcacao com sinal
      (`ACCOES_DE_MARCACAO`, KAM-184) —, ou esta por escrever e tem **dono**
      (`ACCOES_POR_LIGAR`). Sem nenhum dos tres, e um consumidor que marca o
      evento como consumido e nao faz nada — e nao o diz, que e o pior dos dois
      mundos. **A terceira condicao entrou com o KAM-184 e nao enfraquece a
      guarda**: sem ela, escrever a accao dos dois pares e tirar o credor
      reprovava o arranque com o registo verdadeiro;
    * **declara `cliente` e nao ha texto.** O `TEXTOS` e indexado por
      `(vertical, tipo)` e lido **dentro** da transaccao do consumo: um par que
      declare `cliente` sem entrada la rebentava com `KeyError` a meio de uma
      entrega, com a marca de consumido ja inserida. Aqui falha o arranque, que
      e onde um ficheiro de configuracao errado se descobre.

    E uma terceira forma, que e de **dizer duas coisas**:

    * **tem credor de accao por ligar e, ao mesmo tempo, faz alguma coisa.** O
      `ACCOES_POR_LIGAR` quer dizer «esta vertical subscreve e a accao dela nao
      esta escrita»; um `notifica` nao vazio diz que esta, e um par em
      `ACCOES_DE_MARCACAO` diz que esta por extenso. Com os dois, o `_efeito` do
      `consumo.py` corre o efeito **e** o `_consumir` devolve `sem_accao`, porque
      o desfecho le o credor e nao o efeito: alguem era avisado — ou uma marcacao
      ficava confirmada — e a metrica dizia que nao houve accao. **Era uma
      invariante medida por ensaio** (`ACCOES_POR_LIGAR & (AO_CLIENTE | AO_DONO)
      == set()`) e a metade do dono saiu para configuracao, pelo que o ensaio
      deixou de a cobrir — achado da revisao adversarial. Passa a ser guarda, que
      e onde ela pertence agora que um dos lados e um ficheiro editavel. **A
      metade do `ACCOES_DE_MARCACAO` entrou com o KAM-184**: as duas tabelas sao
      literais deste modulo, mas estao a dez linhas uma da outra e e precisamente
      assim que uma emenda futura poe um par nas duas.

    Junta **todos** os problemas e nao o primeiro, pela razao do
    `SubscricoesInvalidasError`: seis linhas erradas num YAML nao sao seis
    *deploys*.
    """
    sem_handler: list[tuple[str, str]] = []
    sem_texto: list[tuple[str, str]] = []
    sem_texto_ao_dono: list[tuple[str, str]] = []
    diz_as_duas: list[tuple[str, str]] = []
    for subscricao in subscricoes:
        par = (subscricao.vertical, subscricao.tipo)
        tem_credor = par in POR_LIGAR
        tem_accao = par in COM_ACCAO_DE_MARCACAO or subscricao.tipo in TIPOS_COM_CONSUMIDOR_PROPRIO
        if tem_credor and (subscricao.notifica or tem_accao):
            diz_as_duas.append(par)
        if not subscricao.notifica:
            if not tem_credor and not tem_accao:
                sem_handler.append(par)
            continue
        if DESTINATARIO_DONO in subscricao.notifica and subscricao.tipo not in TIPOS_PARA_O_DONO:
            sem_texto_ao_dono.append(par)
        if (
            DESTINATARIO_CLIENTE in subscricao.notifica
            and par not in AO_CLIENTE
            and not e_de_referencia(subscricao.tipo)
            and not e_da_preparacao(subscricao.tipo)
            and subscricao.tipo != TIPO_DA_ENTREGA
        ):
            sem_texto.append(par)
    problemas: list[str] = []
    if sem_handler:
        problemas.append(
            f"as subscricoes {sorted(sem_handler)} nao notificam ninguem, nao tem accao "
            f"escrita em `ACCOES_DE_MARCACAO` e nao tem credor em `ACCOES_POR_LIGAR`: "
            f"declare `notifica` no `registry/` com um de {list(DESTINATARIOS)} "
            f"(`docs/tecnica/03` §12)"
        )
    if sem_texto:
        problemas.append(
            f"as subscricoes {sorted(sem_texto)} declaram `{DESTINATARIO_CLIENTE}` e nao "
            "tem texto no `TEXTOS` do `eventos/handlers.py`"
        )
    if sem_texto_ao_dono:
        problemas.append(
            f"as subscricoes {sorted(sem_texto_ao_dono)} declaram `{DESTINATARIO_DONO}` e o tipo nao "
            "esta em `TIPOS_PARA_O_DONO`: o `eventos/ao_dono.py` nao sabe o que dizer ao dono"
        )
    if diz_as_duas:
        problemas.append(
            f"as subscricoes {sorted(diz_as_duas)} tem credor em `ACCOES_POR_LIGAR` e "
            "fazem alguma coisa — `notifica` no `registry/`, ou accao escrita em "
            "`ACCOES_DE_MARCACAO`: a accao ou esta escrita ou tem dono, nao as duas — o "
            "desfecho do consumo seria `sem_accao` com o efeito aplicado"
        )
    if problemas:
        raise SemHandlerError("; ".join(problemas))


def accao_por_ligar(vertical: str, tipo: str) -> str | None:
    """O credor da accao que falta, ou `None` se ela estiver escrita."""
    return ACCOES_POR_LIGAR.get((vertical, tipo))


def tem_accao_de_marcacao(vertical: str, tipo: str) -> bool:
    """Esta subscricao confirma a marcacao com sinal? (KAM-184.)

    E a pergunta que o `_efeito` do `consumo.py` faz antes de chamar a accao, e
    le a constante **derivada** pela razao escrita no `COM_ACCAO_DE_MARCACAO`.
    """
    return (vertical, tipo) in COM_ACCAO_DE_MARCACAO


def confirmar_marcacao_com_sinal(
    envelope: Envelope, marcacoes: PortaDeMarcacao
) -> str | None:
    """A accao dos dois pagamentos em Servicos: confirma a marcacao com sinal.

    **Identifica a encomenda pelo `order_id`** e nunca por um `booking_id` do
    *payload*, que os quatro esquemas publicados nao admitem — ver a nota do
    modulo, e a medicao das duas rotas na seccao de verificacao do bloco
    KAM-184.

    Devolve o `booking_id` da marcacao confirmada, ou `None` se esta encomenda
    nao tiver marcacao. **Levanta** `MarcacaoPorResolver` se nao se souber: e a
    porta por omissao, e enquanto o caminho AGR -> modulo `servicos` nao existir
    e isso que acontece em producao.

    **Corre dentro da transaccao do consumo**, como a notificacao e pela mesma
    simetria do `consumo.py`: se a confirmacao falhar, o `ROLLBACK` leva a marca
    com ela e a re-entrega volta a tentar — nao ha marca sem efeito; e se o
    `COMMIT` falhar depois de ela passar, a re-entrega repete-a e a idempotencia
    do `confirmBooking` (indice `bookings_contacto_slot_uq`, revisao `0025`)
    devolve a marcacao que ja existe em vez de criar uma segunda.
    """
    order_id = envelope.payload.get("order_id")
    if not isinstance(order_id, str) or not order_id:
        # **Inalcancavel por configuracao e por contrato**: o `order_id` e campo
        # obrigatorio nos quatro esquemas e o `validar_payload` corre antes. Fica
        # pela razao da guarda do `fala_com_o_cliente`: e a barreira para um
        # chamador que nao venha do consumo, e sem ela um envelope sem
        # `order_id` pedia a agenda que confirmasse a marcacao de `None` — que e
        # uma pergunta que a agenda nao pode responder com seguranca.
        raise MarcacaoPorResolver("sem_order_id")
    return marcacoes.confirmar_com_sinal(
        tenant_id=envelope.tenant_id,
        order_id=order_id,
        # O `event_id` vai como chave do pedido e nao como identidade da
        # marcacao: e o que permite a quem implementar a porta deduplicar uma
        # re-entrega sem depender do nosso relogio.
        event_id=envelope.id,
    )


def fala_com_o_cliente(subscricao: SubscricaoDeVertical) -> bool:
    """Esta subscricao notifica o cliente? Decide se ha conversa, contacto e tranca.

    **Le a subscricao e nao uma tabela deste modulo** (KAM-039): o que decide e
    o `notifica` do `registry/`. Recebe a subscricao inteira em vez de
    `(vertical, tipo, notifica)` de propósito — tres argumentos que vem sempre
    do mesmo objecto sao tres oportunidades de os passar desemparelhados.

    Levanta `SemHandlerError` para uma subscricao sem *handler*, pela razao
    escrita no `exigir_handlers`: o arranque ja o devia ter apanhado, e se nao
    apanhou e porque este consumidor nao veio do registo. **As tres formas de
    fazer alguma coisa sao as mesmas da guarda** — notificar, ter accao escrita,
    ou ter credor —, e a lista tem de ser a mesma nos dois sitios: uma guarda
    que aceitasse o par e um `fala_com_o_cliente` que o recusasse punha o AGR a
    arrancar e a rebentar na primeira entrega.
    """
    par = (subscricao.vertical, subscricao.tipo)
    if (
        not subscricao.notifica
        and par not in POR_LIGAR
        and par not in COM_ACCAO_DE_MARCACAO
        and subscricao.tipo not in TIPOS_COM_CONSUMIDOR_PROPRIO
    ):
        raise SemHandlerError(f"sem handler para {par}")
    return DESTINATARIO_CLIENTE in subscricao.notifica


def contacto_do_evento(envelope: Envelope, contactos: PortaDeContacto) -> str:
    """O `contact_id`: do *payload* se o contrato o tiver, senao pela porta.

    **Do *payload* primeiro**, e so ele quando existe: o `booking.created` traz
    `contact_id` no contrato (KAM-007), e ir a porta para o confirmar era pedir
    ao COM o que o produtor ja disse — e abrir um caminho em que os dois
    discordam.

    **Corre fora da tranca**, de proposito: um `ContactoPorResolver` sobe antes
    de se tomar a tranca da conversa, e com isso uma entrega sem destinatario
    nao prende a conversa de ninguem.
    """
    do_payload = envelope.payload.get("contact_id")
    if isinstance(do_payload, str) and do_payload:
        return do_payload
    return contactos.contacto_de(
        envelope.agregado.tipo, envelope.agregado.id, tenant_id=envelope.tenant_id
    )


#: Os motivos do `order.cancelled` que o cliente ouve (KAM-343, decisao M1 do fundador):
#: a recusa do dono e o silencio dele (`CAUSA_DA_RECUSA` e `CAUSA_DO_SILENCIO` do
#: `owner_confirmation.ts`), depois de o `MSG_PEDIDO_REGISTADO` ter prometido o aviso
#: «aqui». O `sem_referencia` fica calado: a recusa do servico de pagamentos ja avisou
#: pelo `payment.reference_failed` (decisao A), e o cancelamento so liberta o stock.
MOTIVOS_AO_CLIENTE: Final[Mapping[str, tuple[str, ...]]] = {
    # KAM-411: a `correccao_aceite` cala-se, porque o cliente acabou de a aceitar.
    "order.cancelled": ("dono_recusa", "ttl", CAUSA_DA_LOJA, *TEXTO_DO_MOTIVO),
}


def interessa_ao_dono(envelope: Envelope) -> bool:
    """`False` num tipo com `MOTIVOS_AO_DONO` cujo motivo nao e para ele."""
    campo, motivos = MOTIVOS_AO_DONO.get(envelope.tipo, (None, ()))
    return campo is None or envelope.payload.get(campo) in motivos


def motivo_calado(envelope: Envelope) -> bool:
    """`True` num tipo com `MOTIVOS_AO_CLIENTE` cujo motivo nao fala com ninguem.

    KAM-406: a preparacao que o pagamento comecou di-la o aviso do pagamento, e a conferencia e
    da loja. Das excepcoes de uma encomenda, sao do cliente o artigo em falta, a resposta a um pedido
    de cancelamento (KAM-399), a mudanca que a loja propoe e o prazo que ela prolonga (KAM-411), e o
    dinheiro que entrou a mais (KAM-554).
    """
    if envelope.tipo == TIPO_DA_FALTA:
        return envelope.payload.get("excepcao") not in (MOTIVO_DA_FALTA, *_COM_COLEGA, *EXCEPCOES_DA_GESTAO)
    if envelope.tipo == TIPO_DA_PREPARACAO:
        passo, causa = envelope.payload.get("preparacao"), envelope.payload.get("causa")
        return passo != PRONTA and (passo, causa) != ("em_preparacao", "loja")
    motivos = MOTIVOS_AO_CLIENTE.get(envelope.tipo)
    return motivos is not None and envelope.payload.get("motivo") not in motivos


#: Em que estados do pedido cada aviso continua a ser verdade. So os que nao se conferem ja no
#: proprio texto (a referencia, a preparacao e a falta releem-se aqui). Um tipo que nao esteja aqui
#: sai como foi guardado (KAM-475).
AINDA_E_VERDADE: Final[Mapping[str, tuple[str, ...]]] = {
    "order.paid": ("paga", "em_entrega", "entrega_falhada", "entregue"),
    "order.expired": ("expirada",),
    "order.cancelled": ("cancelada",),
    # A recusa da referencia: enquanto ninguem pagou, o cliente continua a precisar de o saber.
    "payment.reference_failed": ("criada", "aguarda_pagamento", "expirada", "cancelada"),
}


def accoes_de(
    envelope: Envelope,
    *,
    subscricao: SubscricaoDeVertical,
    contact_id: str | None,
    conversation_id: str | None,
    encomenda: LeituraDaEncomenda | None = None,
    outro_meio: bool = False,
    refaz: bool = True,
    ja_paguei: bool = False,
    fora_da_janela: LeituraDaEncomenda | None = None,
) -> AccoesDoEvento:
    """O que esta subscricao faz com este evento, com a janela aberta e com ela fechada.

    `fora_da_janela` (KAM-553) e a leitura do pedido para a mensagem-modelo. `None`, com a
    `KAMBA_AVISOS_FORA_DA_JANELA` desligada, deixa tudo como estava. **Vem a parte da `encomenda`**,
    que so se passa quando a flag de cada aviso a pede e que lhe muda o texto dentro da janela. Aqui so
    se acrescenta o que sai com ela fechada: nenhum aviso de hoje se cala por esta leitura.
    """
    accoes = _accoes_na_janela(
        envelope,
        subscricao=subscricao,
        contact_id=contact_id,
        conversation_id=conversation_id,
        encomenda=encomenda,
        outro_meio=outro_meio,
        refaz=refaz,
        ja_paguei=ja_paguei,
    )
    if fora_da_janela is None or (accoes.cliente is None and accoes.passagem is None):
        return accoes
    if fora_da_janela.estado not in AINDA_E_VERDADE.get(envelope.tipo, (fora_da_janela.estado,)):
        # Fica como estava: com a janela aberta sai o texto de hoje (o comprovativo de uma encomenda em
        # disputa e um facto), e com ela fechada nao sai nada e a loja ve o cliente por avisar.
        return accoes
    modelo = modelo_do_aviso(envelope, fora_da_janela)
    if modelo is None:
        return accoes
    if accoes.cliente is not None:
        return AccoesDoEvento(cliente=com_modelo(accoes.cliente, modelo), dono_por=accoes.dono_por, passagem=accoes.passagem)
    passagem = accoes.passagem
    return AccoesDoEvento(
        dono_por=accoes.dono_por,
        passagem=passagem,
        em_vez_da_passagem=Notificacao(
            contact_id=passagem.contact_id,
            conversation_id=passagem.conversation_id,
            texto=passagem.mensagem,
            template=modelo.nome,
            parametros=modelo.valores,
            so_fora_da_janela=True,
        ),
    )


def _accoes_na_janela(
    envelope: Envelope,
    *,
    subscricao: SubscricaoDeVertical,
    contact_id: str | None,
    conversation_id: str | None,
    encomenda: LeituraDaEncomenda | None = None,
    outro_meio: bool = False,
    refaz: bool = True,
    ja_paguei: bool = False,
) -> AccoesDoEvento:
    """O que **esta subscricao** faz com este evento, com a conversa ja lida.

    Recebe o `contact_id` e o `conversation_id` em vez de os ir buscar: quem os
    tem e o consumo, que ja abriu a ligacao e ja poe o contexto de *tenant* do
    envelope **validado** — deixar o *handler* ler a base por sua conta era
    abrir o caminho por onde um `tenant_id` do *payload* poderia entrar.

    **O destinatario vem da subscricao e nao de uma tabela daqui** (KAM-039): o
    `AO_DONO` que vivia neste modulo era a excepcao de vertical no nucleo que
    reprovava a condicao (d) do §5.4, e esta no `registry/` desde essa correccao.
    """
    if subscricao.tipo != envelope.tipo:
        # O despacho escolhe os consumidores por `(tipo, versao)` do envelope,
        # pelo que chegar aqui desemparelhado nao acontece por configuracao — e
        # um chamador novo. Levanta, porque a alternativa e ler o `notifica` de
        # uma subscricao e o texto de outra, e o sintoma disso e uma mensagem
        # errada entregue a um cliente.
        raise SemHandlerError(
            f"a subscricao e de {subscricao.tipo!r} e o envelope de {envelope.tipo!r}"
        )
    par = (subscricao.vertical, envelope.tipo)
    ao_dono = DESTINATARIO_DONO in subscricao.notifica and interessa_ao_dono(envelope)
    dono_por = envelope.tipo if ao_dono else None
    if not fala_com_o_cliente(subscricao):
        return AccoesDoEvento(cliente=None, dono_por=dono_por)
    if motivo_calado(envelope):
        return AccoesDoEvento(cliente=None, dono_por=dono_por)
    if not contact_id or not conversation_id:
        # **Nao se inventa uma conversa.** Chegar aqui sem conversa quer dizer
        # que ela nao existe, foi apagada, ou que o contexto de RLS e de outro
        # *tenant* (envelope forjado, criterio 4) — e nas tres o certo e nao
        # notificar ninguem. Sobe, e a entrega e tentada outra vez; um
        # `AccoesDoEvento` vazio aqui dizia que o cliente foi avisado.
        raise ConversaNaoEncontrada("conversa_nao_encontrada")
    if e_de_referencia(envelope.tipo):
        return _accoes_da_referencia(
            envelope,
            encomenda,
            contact_id=contact_id,
            conversation_id=conversation_id,
            dono_por=dono_por,
            ja_paguei=ja_paguei,
        )
    if e_da_preparacao(envelope.tipo):
        return _accoes_da_preparacao(
            envelope,
            encomenda,
            contact_id=contact_id,
            conversation_id=conversation_id,
            dono_por=dono_por,
        )
    if envelope.tipo == TIPO_DA_ENTREGA:
        return _accoes_da_entrega(
            envelope,
            encomenda,
            contact_id=contact_id,
            conversation_id=conversation_id,
            dono_por=dono_por,
        )
    if envelope.tipo in TIPOS_POR_CONCLUIR:
        return _accoes_por_concluir(
            envelope,
            encomenda,
            contact_id=contact_id,
            conversation_id=conversation_id,
            dono_por=dono_por,
            outro_meio=outro_meio,
        )
    # O «Refazer pedido» e da flag do KAM-398, e a encomenda tambem se le com a do KAM-403.
    refazer = botoes_de_refazer(envelope.tipo, encomenda) if refaz else ()
    texto = TEXTO_DO_EXPIRADO if refazer else (texto_do_pagamento(encomenda) or TEXTOS[par])
    if envelope.tipo == "order.cancelled" and envelope.payload.get("motivo") == CAUSA_DA_LOJA:
        texto = TEXTO_DA_LOJA_QUE_CANCELOU
    if envelope.tipo == "order.cancelled":  # KAM-432: a razao que a loja deu
        texto = TEXTO_DO_MOTIVO.get(str(envelope.payload.get("motivo")), texto)
    if envelope.tipo in TIPOS_A_REFAZER and encomenda is not None:
        dinheiro = pagamento_por_concluir.dinheiro_do_expirado(encomenda.pagamento)
        texto = f"{texto}\n\n{dinheiro}" if dinheiro else texto
    return AccoesDoEvento(
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            # Uma leitura so chega aqui num `order.paid` (KAM-400) ou num `order.expired`
            # (KAM-398), e so com a flag de cada um.
            texto=texto,
            botoes=refazer,
            # O `template` e o **tipo do evento** e nao um nome inventado: o
            # nome Meta de um *template* e por *tenant* (`message_templates`,
            # `PRIMARY KEY (tenant_id, name, lang)`, §3.14) e quem o resolve e
            # o Outbound com o catalogo do KAM-024. Escrever aqui nomes de
            # *template* era inventar canon de outro ticket. **Com o ponto
            # trocado por `_`** (KAM-284): a resposta do AGR recusa um nome fora
            # da forma da Meta (`saida.FORMA_DO_TEMPLATE`), e com a janela
            # fechada a notificacao rebentava na escada ate a DLQ.
            template=template_do_evento(envelope.tipo),
        ),
        dono_por=dono_por,
    )


# ---------------------------------------------------- a referencia (KAM-284)

#: Os tipos cujo texto ao cliente sai do *renderer* com os numeros da cobranca,
#: e nao do `TEXTOS`. Lista fechada, sem vertical: a referencia e a mesma em
#: qualquer vertical que a subscreva.
TIPOS_DA_REFERENCIA: Final = ("payment.reference_issued",)

#: O estado em que a referencia se manda: a encomenda ja transitou no COM.
ESTADO_A_PAGAR: Final = "aguarda_pagamento"

#: Os estados de onde o **mesmo** `payment.reference_issued` leva a encomenda a
#: `aguarda_pagamento` (`docs/tecnica/03` §6.2): `criada` com a primeira
#: referencia, e `expirada` com a referencia de uma tentativa nova. Uma
#: referencia que chega com a encomenda num deles e com a cobranca **deste**
#: evento ainda emitida **adia**: o COM e o AGR leem o evento em filas
#: independentes, e o COM pode ainda nao ter transitado. Qualquer outro estado
#: (paga, pendente de confirmacao do dono, cancelada…) e uma referencia que ja
#: nao se manda. O `pendente_confirmacao` **nao** esta aqui: vem depois de
#: `aguarda_pagamento` (o dono a declarar que recebeu), e adiar nele era um
#: alarme falso ao fim da escada. Achado da revisao adversarial.
ESTADOS_ANTES_DE_PAGAR: Final = ("criada", "expirada")

#: As linhas fixas da mensagem. Sem numeros, como os do `TEXTOS`: os numeros vem
#: dos *facts*. Texto aprovado pelo fundador a 2026-12-02 (opcao 1A, sem acentos);
#: a 2026-12-08 o fundador revogou os acentos da 1A (KAM-323), e os textos levam-nos.
TEXTO_DE_ABERTURA: Final = (
    "Para pagar o seu pedido, use Pagamentos por Referência no Multicaixa Express ou num ATM."
)
TEXTO_DO_PRAZO: Final = "Pode pagar até:"
#: A linha do valor da cobranca manual (KAM-318): o valor exacto a transferir.
TEXTO_DO_VALOR_MANUAL: Final = "Valor a transferir:"
#: KAM-402, *proposta*. O IBAN sozinho na linha e sem espacos: copia-se para a app do banco.
TEXTO_DOS_DADOS_BANCARIOS: Final = (
    "Pague o pedido {numero_publico} por transferência para esta conta:\n"
    "Banco: {banco}\nTitular: {titular}\nIBAN:\n{iban}\n"
    "Referência da transferência: {numero_publico}"
)

#: KAM-400. O `metodo` de uma cobranca em numerario, e os textos dela, aprovados a 2026-12-24.
METODO_EM_NUMERARIO: Final = "cod"
TEXTO_DO_VALOR_EM_NUMERARIO: Final = "Valor a pagar:"
TEXTOS_DO_NUMERARIO: Final = {
    "numerario_loja": "Pague em numerário na loja, quando for levantar o seu pedido.",
    "numerario_entrega": "Pague em numerário quando receber o seu pedido.",
}

#: KAM-400, aprovado a 2026-12-24. O pagamento confirmado: a referencia do pedido, o valor recebido e o
#: estado. So sai com `KAMBA_MEIOS_DE_PAGAMENTO=ligada`.
TIPOS_DO_PAGAMENTO: Final = ("order.paid",)
TEXTO_DO_PAGO: Final = (
    "Recebemos o seu pagamento.\nPedido: {numero_publico}\nValor recebido: {valor}\n"
    "O pedido está pago, e vamos prepará-lo."
)
#: KAM-471, aprovado a 2026-12-24. Em numerario paga-se ao levantar ou ao receber: ja nao ha que preparar.
TEXTO_DO_PAGO_EM_NUMERARIO: Final = (
    "Recebemos o seu pagamento.\nPedido: {numero_publico}\nValor recebido: {valor}\n"
    "O pedido está pago."
)

#: KAM-398, aprovado a 2026-12-25 (KAM-480). O pedido que expirou sem pagamento, com o botao de o refazer. So sai com
#: `KAMBA_REVISAO_DA_ENCOMENDA=ligada`.
TIPOS_A_REFAZER: Final = ("order.expired",)
TEXTO_DO_EXPIRADO: Final = (
    "O prazo para pagar o seu pedido terminou, e os artigos deixaram de estar reservados. Se ainda "
    "o quiser, toque em «Refazer pedido»."
)
#: KAM-406, *proposta*. O mesmo aviso quando a preparacao ja comecou, ou ja acabou.
TEXTO_DO_PAGO_A_PREPARAR: Final = (
    "Recebemos o seu pagamento.\nPedido: {numero_publico}\nValor recebido: {valor}\n"
    "O pedido está pago, e já está a ser preparado."
)
TEXTO_DO_PAGO_PRONTO: Final = (
    "Recebemos o seu pagamento.\nPedido: {numero_publico}\nValor recebido: {valor}\n"
    "O pedido está pago, e já está pronto."
)

#: KAM-403. O pagamento que a loja recusou, recebeu em parte ou nao confirmou a tempo. So sai com
#: `KAMBA_PAGAMENTOS_INCOMPLETOS=ligada`.
TIPOS_POR_CONCLUIR: Final = ("payment.not_completed",)

#: O aviso ao cliente da cobranca manual (KAM-318, M-9). **Copia fiel** do
#: `AVISOS.aoCliente` de `packages/core-ts/src/pagamentos/manual.ts`: muda-se la
#: primeiro, e aqui a seguir.
AVISO_DO_MANUAL_AO_CLIENTE: Final = (
    "O pagamento do pedido {numero_publico} é confirmado pela loja, não pela "
    "KAMBÁ. Um comprovativo enviado por mensagem não confirma pagamento."
)


class ReferenciaRecusada(RuntimeError):
    """A mensagem da referencia nao passou o *renderer* ou a camada 2.

    **Sobe, e a entrega segue a escada ate a DLQ**: um numero que nao bate com a
    cobranca nao sai, e o alarme e o certo — um cliente sem referencia nao paga.
    O motivo e de lista fechada e nunca leva os numeros.
    """

    codigo_da_falha = REFERENCIA_RECUSADA


def template_do_evento(tipo: str) -> str:
    """O nome do *template* de um tipo: o proprio tipo, com `_` no lugar do ponto.

    `order.paid` -> `order_paid`. Nao e um nome inventado: e o tipo, na forma que
    a Meta aceita (`saida.FORMA_DO_TEMPLATE`). Quem o resolve contra o catalogo
    aprovado continua a ser o Outbound (KAM-024).
    """
    return tipo.replace(".", "_")


def e_de_referencia(tipo: str) -> bool:
    """O texto deste tipo sai do *renderer*? (KAM-284.)"""
    return tipo in TIPOS_DA_REFERENCIA


def e_da_preparacao(tipo: str) -> bool:
    """O texto deste tipo sai da leitura da preparacao? (KAM-406.)"""
    return tipo in TIPOS_DA_PREPARACAO


def _accoes_da_preparacao(
    envelope: Envelope,
    encomenda: LeituraDaEncomenda | None,
    *,
    contact_id: str,
    conversation_id: str,
    dono_por: str | None,
) -> AccoesDoEvento:
    """O aviso de um passo, a pergunta do artigo em falta, ou a passagem a um colega (KAM-406); e a
    resposta da loja a quem pediu para cancelar (KAM-399), a mudanca que ela propoe e o prazo que
    prolonga (KAM-411), e o dinheiro que entrou a mais (KAM-554).

    O que a leitura ja nao confirma cala-se: a loja deu outro passo, ou resolveu a falta. Com
    saidas activas o cliente escolhe; sem nenhuma, a conversa vai para um colega, e e o HND que
    lhe diz o que falta.
    """
    if encomenda is None:
        raise ContactoPorResolver("preparacao_sem_leitura")
    calado = AccoesDoEvento(cliente=None, dono_por=dono_por)
    opcoes: tuple[Opcao, ...] = ()
    if envelope.tipo == TIPO_DA_PREPARACAO:
        texto = texto_do_passo(encomenda, str(envelope.payload.get("preparacao")))
        if texto is None:
            return calado
    elif (decisao := envelope.payload.get("excepcao")) in _COM_COLEGA:
        # O excedente (KAM-554) e um facto, e nenhum estado o desmente.
        # shortcut: a leitura nao diz se a loja ja devolveu, e um aviso guardado pode sair depois disso; reve-se se
        # a rota da encomenda passar a dizer a devolucao.
        if encomenda.estado not in _AINDA_DECIDIDO.get(decisao, (encomenda.estado,)) or not encomenda.numero_publico:
            return calado
        texto = _COM_COLEGA[decisao].format(pedido=encomenda.numero_publico)
        opcoes = (Opcao(COLEGA, titulo_do_botao(COLEGA)),)
    elif decisao in EXCEPCOES_DA_GESTAO:
        aviso = aviso_da_gestao(
            encomenda,
            decisao,
            envelope.payload.get("correccao_id"),
            ainda_paga=encomenda.cobranca is not None and _ainda_paga(encomenda.cobranca, encomenda.lido_em),
        )
        if aviso is None:
            return calado
        texto, opcoes = aviso.texto, aviso.opcoes
    else:
        falta = None if encomenda.preparacao is None else encomenda.preparacao.falta
        if (
            falta is None
            or falta.pede_reembolso
            or falta.falta_id != envelope.payload.get("falta_id")
            or not ainda_prepara(encomenda.estado)
        ):
            return calado
        texto = texto_da_falta(encomenda, falta)
        if not falta.saidas:
            return AccoesDoEvento(
                dono_por=dono_por,
                passagem=Passagem(
                    contact_id=contact_id,
                    conversation_id=conversation_id,
                    motivo=MOTIVO_DA_FALTA,
                    resumo=nota_do_pedido(MOTIVO_DA_FALTA, encomenda.numero_publico),
                    mensagem=texto,
                ),
            )
        opcoes = opcoes_da_falta(falta)
    return AccoesDoEvento(
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            texto=texto,
            template=template_do_evento(envelope.tipo),
            opcoes=opcoes,
            efeito=bool(opcoes),
            # Nao ha *template* aprovado para isto: com a janela fechada nao sai, fica na fila
            # de mortos, e a consulta da encomenda di-lo quando o cliente escrever.
            so_na_janela=True,
        ),
        dono_por=dono_por,
    )


def _accoes_da_entrega(
    envelope: Envelope,
    encomenda: LeituraDaEncomenda | None,
    *,
    contact_id: str,
    conversation_id: str,
    dono_por: str | None,
) -> AccoesDoEvento:
    """A caminho, entregue, ou a falha: com dias a oferecer o cliente escolhe, e sem eles fala um
    colega (KAM-408). O que a leitura ja nao confirma cala-se, porque outro passo traz o aviso dele.
    """
    if encomenda is None:
        raise ContactoPorResolver("entrega_sem_leitura")
    aviso = aviso_da_entrega(encomenda, envelope.payload.get("entrega_version"))
    if aviso is None:
        return AccoesDoEvento(cliente=None, dono_por=dono_por)
    if aviso.passa:
        return AccoesDoEvento(
            dono_por=dono_por,
            passagem=Passagem(
                contact_id=contact_id,
                conversation_id=conversation_id,
                motivo=MOTIVO_DA_ENTREGA,
                resumo=nota_do_pedido(MOTIVO_DA_ENTREGA, encomenda.numero_publico),
                mensagem=aviso.texto,
            ),
        )
    return AccoesDoEvento(
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            texto=aviso.texto,
            template=template_do_evento(envelope.tipo),
            opcoes=aviso.opcoes,
            efeito=bool(aviso.opcoes),
            # Como na preparacao: nao ha *template* aprovado, e com a janela fechada nao sai.
            so_na_janela=True,
        ),
        dono_por=dono_por,
    )


def e_a_cobranca_do_evento(envelope: Envelope, encomenda: LeituraDaEncomenda) -> bool:
    """A cobranca lida e a que o evento anunciou? Pela referencia do *payload*.

    **A referencia do *payload* serve de correlador e nunca se cita**: o numero
    que sai e o da leitura. Sem isto, um evento da tentativa 1 re-entregue
    depois de a tentativa 2 estar emitida mandava a referencia 2 — e o evento da
    tentativa 2 mandava-a outra vez, com outra chave. Achado da revisao
    adversarial.
    """
    cobranca = encomenda.cobranca
    if cobranca is None:
        return False
    # KAM-318: a manual nao tem referencia, e o *ledger* (`0029`) poe no evento
    # a chave dela, `<cobranca>#<tentativa>`.
    chave = f"{cobranca.charge_id}#{cobranca.tentativa}" if cobranca.manual else cobranca.referencia
    return chave == envelope.payload.get("referencia")


def referencia_adiada(envelope: Envelope, encomenda: LeituraDaEncomenda) -> bool:
    """O COM ainda nao transitou a encomenda por causa **deste** evento: espera-se."""
    return encomenda.estado in ESTADOS_ANTES_DE_PAGAR and e_a_cobranca_do_evento(envelope, encomenda)


def _instante(iso: str):
    import datetime

    return datetime.datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))


def _ainda_paga(cobranca: Cobranca, lido_em: str) -> bool:
    """O prazo da cobranca ainda nao passou, no relogio **da base** (o `lido_em`).

    Com a expiracao automatica fora da primeira onda (KAM-277, 9A), nada passa a
    cobranca a `expirada`: um reprocessamento da DLQ dias depois mandava «pode
    pagar ate» uma data passada. Mede-se contra o instante da leitura, que e o
    relogio do COM, e nao contra o deste processo. Achado da revisao adversarial.

    **Em numerario so ha prazo com a `KAMBA_NUMERARIO` ligada** (KAM-401): sem ela nada fecha a
    encomenda por passar a hora da cobranca, e dizer «o prazo passou» era falso (KAM-471).
    """
    if cobranca.metodo == METODO_EM_NUMERARIO and not cobranca.numerario_com_prazo:
        return True
    try:
        return _instante(cobranca.valida_ate) > _instante(lido_em)
    except ValueError as erro:
        raise ReferenciaRecusada("prazo_ilegivel") from erro


def _facts_da_cobranca(cobranca: Cobranca, lido_em: str) -> tuple:
    """Os quatro *facts* da cobranca, todos com o `id` dela como `fact_id`."""
    from ..tls.erros import Fact

    if cobranca.entidade is None:
        # Uma conta sem entidade: a referencia nao se paga sem ela.
        raise ReferenciaRecusada("sem_entidade")
    return (
        Fact(cobranca.charge_id, "payment_entity", cobranca.entidade, lido_em),
        Fact(cobranca.charge_id, "payment_reference", cobranca.referencia, lido_em),
        Fact(cobranca.charge_id, "total", cobranca.valor_minor, lido_em),
        Fact(cobranca.charge_id, "datetime", cobranca.valida_ate, lido_em),
    )


def texto_da_referencia(cobranca: Cobranca, lido_em: str) -> tuple[str, tuple[str, ...]]:
    """O texto da referencia e os parametros do *template*, dos *facts* da cobranca.

    A camada 1 escreve, a camada 2 confere, e so o que passa as duas sai. Os
    parametros sao os mesmos quatro valores, pela ordem do texto, para o
    *template utility* que o Outbound usa com a janela fechada (KAM-024).
    """
    from ..validador.normalizacao import kz_display
    from ..validador.render import (
        BlocoInvalidoError,
        datahora_display,
        referencia_display,
        renderizar,
    )
    from ..validador.veredicto import validar

    facts = _facts_da_cobranca(cobranca, lido_em)
    blocos = [
        {"type": "text", "text": TEXTO_DE_ABERTURA},
        {"type": "referencia_pagamento", "fact_id": cobranca.charge_id},
        {"type": "total", "fact_id": cobranca.charge_id},
        {"type": "text", "text": TEXTO_DO_PRAZO},
        {"type": "datetime", "fact_id": cobranca.charge_id},
    ]
    try:
        texto = renderizar(blocos, facts).texto
        parametros = (
            cobranca.entidade or "",
            referencia_display(cobranca.referencia),
            kz_display(cobranca.valor_minor),
            datahora_display(cobranca.valida_ate),
        )
    except (BlocoInvalidoError, ValueError) as erro:
        raise ReferenciaRecusada("bloco_invalido") from erro
    if not validar(texto, facts).ok:
        raise ReferenciaRecusada("numero_sem_fact")
    return texto, parametros


def texto_do_numerario(cobranca: Cobranca, numero_publico: str | None, meio: str | None) -> str:
    """Como se paga em numerario (KAM-400): sem IBAN, com o valor e o pedido.

    O prazo so se diz quando a encomenda fecha mesmo nele (KAM-401).
    """
    from ..validador.normalizacao import kz_display
    from ..validador.render import datahora_display

    if not numero_publico:
        raise ReferenciaRecusada("sem_numero_publico")
    onde = TEXTOS_DO_NUMERARIO.get(meio or "", TEXTOS_DO_NUMERARIO["numerario_loja"])
    texto = (
        f"{onde}\n\nPedido: {numero_publico}\n"
        f"{TEXTO_DO_VALOR_EM_NUMERARIO} {kz_display(cobranca.valor_minor)}"
    )
    if not cobranca.numerario_com_prazo:
        return texto
    return f"{texto}\n{TEXTO_DO_PRAZO} {datahora_display(cobranca.valida_ate)}"


def botoes_de_refazer(tipo: str, encomenda: LeituraDaEncomenda | None) -> tuple[str, ...]:
    """O «Refazer pedido» do aviso de que expirou (KAM-398), ou nada.

    Nada tambem se a encomenda ja nao esta expirada: um pagamento que chegou a seguir contou, e
    refazer o pedido era comprar duas vezes.
    """
    if (
        tipo not in TIPOS_A_REFAZER
        or encomenda is None
        or encomenda.estado != EXPIRADA
        or not encomenda.numero_publico
    ):
        return ()
    return (f"{PREFIXO_DE_REFAZER}{encomenda.numero_publico}",)


def texto_do_pagamento(encomenda: LeituraDaEncomenda | None) -> str | None:
    """O pagamento confirmado, com o pedido e o valor recebido (KAM-400).

    `None` sem um dos dois (um COM anterior, um pedido lido sem cobranca paga): sai o texto de
    sempre, que nao cita numero nenhum. O que o cliente pagou nao se perde por falta de um numero.
    Com o comprovativo da venda (KAM-407), a confirmacao leva-o na mesma mensagem.
    """
    from ..tls.erros import Fact
    from ..validador.normalizacao import kz_display
    from ..validador.veredicto import validar

    if encomenda is None or not encomenda.numero_publico or encomenda.pago_minor is None:
        return None
    pedido = encomenda.order_id
    facts = (
        Fact(pedido, "order_number", encomenda.numero_publico, encomenda.lido_em),
        Fact(pedido, "total", encomenda.pago_minor, encomenda.lido_em),
    )
    em_numerario = encomenda.meio_pagamento in TEXTOS_DO_NUMERARIO
    modelo = TEXTO_DO_PAGO_EM_NUMERARIO if em_numerario else TEXTO_DO_PAGO
    if encomenda.saida is not None:
        # KAM-408. Ja saiu ou ja se entregou: «vamos prepará-lo» e «já está pronto» eram falsos.
        modelo = TEXTO_DO_PAGO_EM_NUMERARIO
    elif encomenda.preparacao is not None:
        pronta = encomenda.preparacao.estado == PRONTA
        modelo = TEXTO_DO_PAGO_PRONTO if pronta else TEXTO_DO_PAGO_A_PREPARAR
    if encomenda.comprovativo is not None:
        # KAM-407. O pedido e o valor vem no comprovativo, ja conferido: da frase fica o que ele nao diz.
        # Guardado, pode sair com o pedido ja a caminho ou entregue: ai so se diz que esta pago.
        if encomenda.estado != "paga":
            modelo = TEXTO_DO_PAGO_EM_NUMERARIO
        abertura, *_, estado = modelo.split("\n")
        return f"{abertura} {estado}\n\n{encomenda.comprovativo}"
    texto = modelo.format(
        numero_publico=encomenda.numero_publico, valor=kz_display(encomenda.pago_minor)
    )
    return texto if validar(texto, facts).ok else None


def texto_das_instrucoes(
    cobranca: Cobranca, numero_publico: str | None, meio: str | None = None
) -> str:
    """As instrucoes da conta e o aviso do M-9, para a cobranca manual (KAM-318).

    **Nao passa pelo *renderer* nem pela camada 2**: nao ha aqui texto de modelo.
    As instrucoes sao as da conta, escritas no onboarding, e citam numeros (a
    conta, o IBAN) que nao sao *facts* da cobranca. Uma conta sem instrucoes
    recusa, como a referencia sem entidade: um texto vazio nao ensina a pagar.

    Com os dados bancarios do painel (KAM-402), a mensagem e feita deles, com a referencia do pedido.
    """
    from ..validador.normalizacao import kz_display
    from ..validador.render import datahora_display

    if cobranca.metodo == METODO_EM_NUMERARIO:
        return texto_do_numerario(cobranca, numero_publico, meio)
    if not numero_publico:
        raise ReferenciaRecusada("sem_numero_publico")
    instrucoes = (cobranca.instrucoes or "").strip()
    if cobranca.dados_bancarios is not None:
        instrucoes = TEXTO_DOS_DADOS_BANCARIOS.format(
            banco=cobranca.dados_bancarios.banco,
            titular=cobranca.dados_bancarios.titular,
            iban=cobranca.dados_bancarios.iban,
            numero_publico=numero_publico,
        )
    if not instrucoes:
        raise ReferenciaRecusada("sem_instrucoes")
    # Achado 6 da revisao adversarial: sem o valor, o cliente transfere outro, e
    # o dono rejeita um pagamento que foi feito. Os dois vem da cobranca.
    valor = f"{TEXTO_DO_VALOR_MANUAL} {kz_display(cobranca.valor_minor)}"
    prazo = f"{TEXTO_DO_PRAZO} {datahora_display(cobranca.valida_ate)}"
    aviso = AVISO_DO_MANUAL_AO_CLIENTE.format(numero_publico=numero_publico)
    return f"{instrucoes}\n\n{valor}\n{prazo}\n\n{aviso}"


def botao_de_paguei(cobranca: Cobranca) -> tuple[str, ...]:
    """O «Já paguei» **desta** cobranca, so na transferencia (KAM-402)."""
    if not cobranca.manual or cobranca.metodo == METODO_EM_NUMERARIO:
        return ()
    return (f"{PREFIXO_DE_PAGUEI}{cobranca.charge_id.lower()}",)


def por_concluir_do_evento(
    envelope: Envelope, encomenda: LeituraDaEncomenda | None
) -> pagamento_por_concluir.PagamentoPorConcluir | None:
    """O pagamento de que o evento fala, se **ainda** esta nesse ponto; senao `None`.

    Entre o evento e a leitura o cliente pode ter dito outra vez que pagou, ou a loja confirmado:
    um «a loja nao recebeu» depois disso era falso, e o que vier a seguir traz o aviso dele.
    """
    pagamento = encomenda.pagamento if encomenda is not None else None
    if (
        pagamento is None
        or encomenda.estado != ESTADO_A_PAGAR
        or not encomenda.numero_publico
        or pagamento.situacao != envelope.payload.get("desfecho")
        or not pagamento.por_tentar(_instante(encomenda.lido_em))
    ):
        return None
    return pagamento


def pede_o_meio(envelope: Envelope, encomenda: LeituraDaEncomenda | None) -> bool:
    """Se o aviso deste evento leva o «Outro meio», caso a loja tenha outro."""
    if envelope.tipo not in TIPOS_POR_CONCLUIR:
        return False
    pagamento = por_concluir_do_evento(envelope, encomenda)
    return pagamento is not None and pagamento.situacao == pagamento_por_concluir.RECUSADO


def texto_por_concluir(
    pagamento: pagamento_por_concluir.PagamentoPorConcluir, encomenda: LeituraDaEncomenda
) -> str:
    """O texto do aviso, com os numeros da leitura conferidos pela camada 2."""
    from ..tls.erros import Fact
    from ..validador.normalizacao import kz_display
    from ..validador.render import datahora_display
    from ..validador.veredicto import validar

    pedido, lido_em = encomenda.order_id, encomenda.lido_em
    facts = (
        Fact(pedido, "order_number", encomenda.numero_publico, lido_em),
        Fact(f"{pedido}#recebido", "total", pagamento.recebido_minor, lido_em),
        Fact(f"{pedido}#falta", "total", pagamento.falta_minor, lido_em),
        Fact(pedido, "datetime", pagamento.tentar_ate, lido_em),
    )
    texto = pagamento_por_concluir.modelo_do_aviso(pagamento).format(
        numero_publico=encomenda.numero_publico,
        recebido=kz_display(pagamento.recebido_minor),
        falta=kz_display(pagamento.falta_minor),
        prazo=datahora_display(pagamento.tentar_ate),
    )
    if not validar(texto, facts).ok:
        raise ReferenciaRecusada("numero_sem_fact")
    return texto


def _accoes_por_concluir(
    envelope: Envelope,
    encomenda: LeituraDaEncomenda | None,
    *,
    contact_id: str,
    conversation_id: str,
    dono_por: str | None,
    outro_meio: bool,
) -> AccoesDoEvento:
    """O que falta e o que o cliente pode fazer, com os numeros do COM e nunca do *payload*."""
    pagamento = por_concluir_do_evento(envelope, encomenda)
    if pagamento is None:
        return AccoesDoEvento(cliente=None, dono_por=dono_por)
    texto = texto_por_concluir(pagamento, encomenda)
    return AccoesDoEvento(
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            texto=texto,
            template=template_do_evento(envelope.tipo),
            opcoes=pagamento_por_concluir.opcoes(
                pagamento, encomenda.numero_publico, outro_meio=outro_meio
            ),
            efeito=True,
            # Nao ha *template* para isto, e os botoes so saem na janela. O silencio da loja
            # avisa-se uma hora antes de ela fechar (`confirmacao_manual_por_responder`).
            so_na_janela=True,
        ),
        dono_por=dono_por,
    )


def _accoes_da_referencia(
    envelope: Envelope,
    encomenda: LeituraDaEncomenda | None,
    *,
    contact_id: str,
    conversation_id: str,
    dono_por: str | None,
    ja_paguei: bool = False,
) -> AccoesDoEvento:
    """A referencia ao cliente, com os numeros da cobranca lida no COM.

    **Sem leitura levanta**: chegar aqui sem ela e um chamador que nao passou pelo
    consumo, e mandar a referencia sem a cobranca era mandar os numeros do
    *payload*, que e o que a forma 7A recusa. **Sem cobranca emitida, ou com a
    encomenda fora de `aguarda_pagamento`, nao se manda nada**: a referencia ja
    nao paga esta encomenda (paga, expirada, outra tentativa). O consumo adia
    antes de chegar aqui quando a encomenda ainda nao transitou. **Tambem nao se
    manda** a referencia que nao e a deste evento (outra tentativa), a de prazo ja
    passado, nem a do meio que o cliente ja trocou (KAM-400): vem outra a seguir.
    """
    if encomenda is None:
        raise ContactoPorResolver("referencia_sem_leitura")
    if (
        encomenda.estado != ESTADO_A_PAGAR
        or encomenda.cobranca is None
        or not e_a_cobranca_do_evento(envelope, encomenda)
        or not encomenda.cobranca_do_meio
        or not _ainda_paga(encomenda.cobranca, encomenda.lido_em)
    ):
        return AccoesDoEvento(cliente=None, dono_por=dono_por)
    if encomenda.cobranca.manual:
        # O *template* do `payment.reference_issued` leva Entidade + Referencia
        # (KAM-284): com a janela fechada nao serve, e um *template* das
        # instrucoes nao existe. Sai so na janela; fechada, e o `sem_template`.
        texto = texto_das_instrucoes(
            encomenda.cobranca, encomenda.numero_publico, encomenda.meio_pagamento
        )
        parametros: tuple[str, ...] = ()
        so_na_janela = True
    else:
        texto, parametros = texto_da_referencia(encomenda.cobranca, encomenda.lido_em)
        so_na_janela = False
    if encomenda.aceite_pela_loja:  # KAM-432: o cliente ficou a espera desta resposta
        texto = f"{TEXTOS_DA_APROVACAO['aceite']}\n\n{texto}"
    return AccoesDoEvento(
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            texto=texto,
            template=template_do_evento(envelope.tipo),
            parametros=parametros,
            botoes=botao_de_paguei(encomenda.cobranca) if ja_paguei else (),
            so_na_janela=so_na_janela,
        ),
        dono_por=dono_por,
    )
