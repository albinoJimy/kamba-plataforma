"""Os avisos ao cliente que ficaram por dar (KAM-475).

Fora do modo `bot` o assistente nao escreve ao cliente. O aviso de um evento guarda-se na
`platform.held_notices`, na transaccao que marca o evento como consumido, e sai quando a conversa
volta ao assistente, **se ainda for verdade**. Ate la, um colega que esteja a atender recebe uma
nota privada, e a loja ve no painel que o cliente esta por avisar.

    guardar           o evento chega com um colega, com o dono ou em pausa
                      -> linha `guardado` + `conversation.notice_held`
    a conversa muda   `conversation.mode_changed`, ou o proprio `conversation.notice_held`
      com um colega   -> uma nota, com o que ainda nao foi anotado
      em `bot`        -> rele cada pedido, e envia **um** aviso por pedido
      dono, pausa     -> nada: fica guardado

**Um pedido que expirou guarda-se tambem em `bot`** (KAM-477): espera um minuto pelos outros do
mesmo cliente, que saem todos numa mensagem, e de noite espera pelas oito. Quem o acorda e o
proprio `conversation.notice_held`, e de noite a volta do lote, pelo `sai_apos`.

**Os dois eventos fazem a mesma coisa**, e e isso que fecha as corridas: seja qual for a ordem em
que chegam, le-se a conversa de agora, sob a tranca, e age-se sobre o que esta guardado.

**Nao ha aqui lista de tipos.** O que se guarda e o que o `notifica: [cliente]` do `registry/`
manda avisar; o texto da nota sai do proprio aviso, e um tipo novo entra sem se mexer aqui.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Final

from kamba_core.eventos.entrega import SQL_ENVELOPE_DO_ARQUIVO

from ..encomenda_incerta import TIPO_DA_INCERTA
from ..escolhas import Opcao
from ..handoff.portas import HandoffIndisponivel
from ..handoff.servico import TIMEOUT_DO_HND_S, Transporte, _transporte_httpx
from ..pagamento_por_concluir import TEXTO_DE_QUEM_JA_PAGOU, PagamentoPorConcluir
from ..saida import PREFIXO_DE_REFAZER, titulo_do_botao
from ..tls.saida_da_encomenda import FALHADA, TEXTOS_DA_ENTREGA_FEITA, TIPO_DA_ENTREGA
from ..tls.correccao import CORRECCAO_PROPOSTA, PRAZO_PROLONGADO
from ..tls.preparacao import COLEGA, PRONTA, TEXTOS_DA_PREPARACAO, TIPO_DA_FALTA, TIPO_DA_PREPARACAO
from . import handlers
from .encomenda import LeituraDaEncomenda
from .envelope import Envelope, ler_envelope
from .fora_da_janela import com_modelo, modelo_dos_expirados
from .notificacao import Notificacao
from .turnos import Conversa

#: Os dois eventos que mandam olhar para o que esta guardado.
TIPOS_DOS_GUARDADOS: Final = handlers.TIPOS_DOS_GUARDADOS

GUARDADO: Final = "guardado"
ENVIADO: Final = "enviado"
CALADO: Final = "calado"
POR_AVISAR: Final = "por_avisar"
ESTADOS: Final = (GUARDADO, ENVIADO, CALADO, POR_AVISAR)

#: Porque um aviso esta no estado em que esta. Lista fechada, a do dicionario §3.112.
MOTIVO_DA_PASSAGEM: Final = "passagem_a_espera"
MOTIVO_DA_VOLTA: Final = "conversa_voltou"
MOTIVO_SUBSTITUIDO: Final = "substituido"
MOTIVO_JA_NAO_E: Final = "ja_nao_e_verdade"
MOTIVO_COM_O_COLEGA: Final = "tratado_pelo_colega"
MOTIVO_JANELA: Final = "janela_fechada"
MOTIVO_SEM_ARQUIVO: Final = "sem_arquivo"
#: O pedido nunca se conseguiu ler, ou o envio foi recusado por outra razao.
MOTIVO_NAO_SAIU: Final = "nao_saiu"

#: KAM-477 e KAM-478, dicionario §3.118.
MOTIVO_A_JUNTAR: Final = "a_juntar"
MOTIVO_DE_NOITE: Final = "horas_de_silencio"
MOTIVO_SEM_CONVERSA: Final = "sem_conversa"

#: Os avisos que nao pedem nada com urgencia, que chegam aos varios e que ninguem quer receber de
#: noite. Lista fechada, e curta de proposito: um pagamento ou um pedido pronto diz-se logo.
JUNTAM_SE: Final = ("order.expired",)
#: Quanto o primeiro espera pelos outros. A expiracao corre em serie, e cinco pedidos levaram sete
#: segundos em `staging`. *Proposta*, por calibrar.
ESPERA_PARA_JUNTAR_S: Final = 60
#: As horas de silencio, em Luanda: as do lembrete do carrinho (`services/com/src/carrinhos/lembrete.ts`).
ABRE_H: Final = 8
FECHA_H: Final = 20
#: Luanda esta uma hora a frente do UTC todo o ano.
_LUANDA: Final = timezone(timedelta(hours=1))
#: Uma lista do WhatsApp leva dez linhas, e o texto diz os mesmos.
TECTO_DOS_JUNTOS: Final = 10

#: O modo `humano`, em que ha uma conversa aberta com um colega.
MODO_HUMANO: Final = "humano"

#: Quanto se espera pela resposta a mensagem que devolveu a conversa ao assistente. O mesmo
#: tecto da `resposta_por_entregar` (KAM-361), *proposta*.
TECTO_DA_RESPOSTA_S: Final = 120

#: Guarda, ou volta a guardar um aviso que tinha ficado `por_avisar` e que a fila de mortos repetiu.
SQL_GUARDAR: Final = """
  INSERT INTO platform.held_notices
    (tenant_id, consumer, event_id, destinatario, tipo, order_id, contact_id, conversation_id,
     estado, motivo, sai_apos)
  VALUES (%s, %s, %s, 'cliente', %s, %s, %s, %s, %s, %s, %s)
      ON CONFLICT (tenant_id, consumer, event_id, destinatario) DO UPDATE
     SET estado = EXCLUDED.estado, motivo = EXCLUDED.motivo, sai_apos = EXCLUDED.sai_apos,
         junto_a = NULL, nota_at = NULL, mudado_at = now()
"""

#: KAM-478. O contacto existe nesta loja e nao tem conversa: nao ha por onde lhe falar, e a loja
#: ve-o no painel. Sem o contacto nao escreve nada, nem com um que se fundiu noutro: a conversa e do
#: que ficou, e dizer «sem conversa» era falso.
SQL_SEM_CONVERSA: Final = f"""
  INSERT INTO platform.held_notices
    (tenant_id, consumer, event_id, destinatario, tipo, order_id, contact_id, estado, motivo)
  SELECT c.tenant_id, %s, %s, 'cliente', %s, %s, c.contact_id, '{POR_AVISAR}', '{MOTIVO_SEM_CONVERSA}'
    FROM platform.contacts c
   WHERE c.tenant_id = %s AND c.contact_id = %s AND c.merged_into IS NULL
      ON CONFLICT (tenant_id, consumer, event_id, destinatario) DO UPDATE
     SET estado = EXCLUDED.estado, motivo = EXCLUDED.motivo, mudado_at = now()
"""

SQL_EMITIR_GUARDADO: Final = (
    "SELECT platform.evt_emitir('conversation.notice_held', 1::smallint, %s::uuid, 'conversation', %s, "
    "jsonb_build_object('thread_id', %s::text, 'conversation_id', %s::text, 'contact_id', %s::text))"
)

#: O que esta por dar numa conversa, por este consumidor, do mais antigo ao mais novo. Pela conversa,
#: e nao pelo contacto: numa fusao de contactos e ela que muda de dono. `FOR UPDATE` nao: quem muda
#: estas linhas fa-lo sob a tranca da conversa, ou volta a guardar.
SQL_GUARDADOS: Final = """
  SELECT h.event_id::text, h.tipo, h.order_id::text, h.supressoes, h.nota_at IS NOT NULL,
         ceil(extract(epoch FROM h.sai_apos - now()))::integer
    FROM platform.held_notices h
   WHERE h.tenant_id = %s AND h.consumer = %s AND h.conversation_id = %s AND h.estado = 'guardado'
     AND h.destinatario = 'cliente'
   ORDER BY h.criado_at, h.event_id
"""

SQL_MUDAR: Final = """
  UPDATE platform.held_notices
     SET estado = %s, motivo = %s, mudado_at = now()
   WHERE tenant_id = %s AND consumer = %s AND event_id = %s AND estado <> %s
     AND destinatario = 'cliente'
"""

#: Saiu dentro da mensagem de outro (KAM-477). Se o guarda do envio a calar, voltam os dois.
SQL_JUNTAR: Final = f"""
  UPDATE platform.held_notices
     SET estado = '{ENVIADO}', motivo = %s, junto_a = %s, mudado_at = now()
   WHERE tenant_id = %s AND consumer = %s AND event_id = %s AND estado = '{GUARDADO}'
     AND destinatario = 'cliente'
"""

SQL_ESPERAR: Final = f"""
  UPDATE platform.held_notices
     SET sai_apos = %s, motivo = '{MOTIVO_DE_NOITE}', mudado_at = now()
   WHERE tenant_id = %s AND consumer = %s AND event_id = ANY(%s::uuid[]) AND estado = '{GUARDADO}'
     AND destinatario = 'cliente'
"""

#: Um aviso acabou de sair sobre este pedido: os que ele torna escusados deixam de estar por dar. Os
#: tipos do ultimo parametro ficam: ver `_ficam_por_dar`.
SQL_SUBSTITUIR: Final = """
  UPDATE platform.held_notices
     SET estado = 'calado', motivo = 'substituido', mudado_at = now()
   WHERE tenant_id = %s AND consumer = %s AND order_id = %s AND event_id <> %s
     AND tipo <> ALL(%s::text[]) AND estado IN ('guardado', 'por_avisar')
     AND destinatario = 'cliente'
"""

SQL_ANOTAR: Final = """
  UPDATE platform.held_notices
     SET nota_at = now()
   WHERE tenant_id = %s AND consumer = %s AND event_id = ANY(%s::uuid[]) AND estado = 'guardado'
     AND destinatario = 'cliente'
"""

#: Quantas vezes este aviso ja se calou no envio: a chave seguinte leva o numero.
SQL_SUPRESSOES: Final = """
  SELECT supressoes FROM platform.held_notices
   WHERE tenant_id = %s AND consumer = %s AND event_id = %s AND destinatario = 'cliente'
"""

#: A ultima mensagem do cliente e recente e ainda nao teve resposta do assistente: foi
#: provavelmente ela que devolveu a conversa, e a resposta dela sai primeiro. Se foi a loja que a
#: devolveu depois dessa mensagem, ela era para o colega: o assistente nao lhe responde, e esperar
#: pela resposta era atrasar o aviso ate ao tecto (KAM-634).
SQL_MENSAGEM_POR_RESPONDER: Final = f"""
  SELECT c.last_inbound_at > now() - make_interval(secs => {TECTO_DA_RESPOSTA_S})
         AND NOT EXISTS (
               SELECT 1 FROM platform.agent_replies r
                WHERE r.tenant_id = c.tenant_id AND r.conversation_id = c.id
                  AND r.canal = 'whatsapp' AND r.criado_at >= c.last_inbound_at)
         AND NOT EXISTS (
               SELECT 1 FROM platform.handoffs h
                WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id
                  AND h.status = 'resumed' AND h.resumed_at >= c.last_inbound_at)
    FROM platform.conversations c
   WHERE c.tenant_id = %s AND c.id = %s
"""

#: Varios pedidos que expiraram, numa mensagem so (KAM-477). *Proposta*.
TEXTO_DOS_EXPIRADOS: Final = "O prazo para pagar estes pedidos terminou, e os artigos deixaram de estar reservados:"
TEXTO_DE_MAIS_EXPIRADOS: Final = "- e mais {quantos}"
TEXTO_DE_REFAZER_UM: Final = "Se ainda quiser algum, escolha qual quer refazer."
TEXTO_DE_PEDIR_UM: Final = "Se ainda quiser algum, diga-me o que procura."

#: A nota ao colega. *Proposta*. So o colega a ve, no Chatwoot.
NOTA_ABERTURA: Final = "O cliente ainda não recebeu este aviso, porque a conversa está consigo:"
NOTA_FECHO: Final = (
    "Pode dizer-lho já. Se não disser, o assistente envia-o quando a conversa voltar a ele, se ainda "
    "for verdade."
)
NOTA_DA_REFERENCIA: Final = "A referência para pagar já está pronta. O assistente envia-lhe os dados."
NOTA_DAS_SAIDAS: Final = "O que o cliente pode escolher: {saidas}."
#: Uma falta sem opcoes activas: na volta ja nao se pergunta, porque um colega a tratou.
NOTA_SEM_SAIDAS: Final = "Combine com o cliente como resolver: o assistente não lhe vai perguntar nada sobre isto."
#: Um pedido que nao se conseguiu ler ate ao fim das tentativas.
NOTA_POR_LER: Final = "Há uma novidade no pedido dele que não consegui ler. Veja o pedido no painel."
NOTA_DO_PEDIDO: Final = "Pedido: {numero_publico}"

#: O tecto do corpo da nota no HND (`TECTO_DO_TEXTO`).
TECTO_DA_NOTA: Final = 4_000


@dataclass(frozen=True, slots=True)
class Aviso:
    """Uma linha guardada, com o envelope do evento. `None` se o arquivo ja nao o tem."""

    event_id: str
    tipo: str
    order_id: str | None
    supressoes: int
    com_nota: bool
    envelope: Envelope | None
    #: Quantos segundos faltam para poder sair. `None` ou negativo: ja pode.
    falta_s: int | None = None


@dataclass(frozen=True, slots=True)
class Envio:
    """O aviso que sai de um pedido, ja relido."""

    aviso: Aviso
    accoes: handlers.AccoesDoEvento
    #: Os outros pedidos que a mesma mensagem diz (KAM-477).
    juntos: tuple[Aviso, ...] = ()
    numero_publico: str | None = None
    #: O dinheiro do pedido (KAM-403). `None` com a flag desligada.
    pagamento: PagamentoPorConcluir | None = None


@dataclass(frozen=True, slots=True)
class Plano:
    """O que fazer com o que esta guardado, decidido antes da transaccao."""

    envios: tuple[Envio, ...] = ()
    calados: tuple[tuple[Aviso, str], ...] = ()
    nota: str | None = None
    anotados: tuple[str, ...] = field(default=())
    #: Os que esperam pelas oito (KAM-477).
    de_noite: tuple[str, ...] = field(default=())
    #: Ha pedidos expirados que ainda esperam pelos outros, e este plano ja envia o resto.
    por_juntar: bool = False
    #: Os avisos dos pedidos que nao se conseguiram ler, e a primeira falha. Nao prendem os outros.
    falhados: tuple[Aviso, ...] = ()
    erro: Exception | None = None

    @property
    def vazio(self) -> bool:
        return not (self.envios or self.calados or self.nota or self.de_noite)


def e_dos_guardados(tipo: str) -> bool:
    return tipo in TIPOS_DOS_GUARDADOS


def contacto_da_conversa(envelope: Envelope) -> str:
    """O contacto do `thread_id`, `{tenant_id}:{contact_id}`, que os dois eventos trazem."""
    return str(envelope.payload.get("thread_id", "")).rpartition(":")[2]


def fora_do_silencio(quando: datetime) -> datetime:
    """O proprio instante, ou as oito da manha seguintes se cair nas horas de silencio."""
    luanda = quando.astimezone(_LUANDA)
    if ABRE_H <= luanda.hour < FECHA_H:
        return quando
    abre = luanda.replace(hour=ABRE_H, minute=0, second=0, microsecond=0)
    return abre if luanda < abre else abre + timedelta(days=1)


def junta_se(tipo: str) -> bool:
    return tipo in JUNTAM_SE


def quando_sai(tipo: str, agora: datetime) -> datetime | None:
    """A partir de quando o aviso pode sair. `None` nos que saem logo que a conversa voltar."""
    if not junta_se(tipo):
        return None
    abre = fora_do_silencio(agora)
    return agora + timedelta(seconds=ESPERA_PARA_JUNTAR_S) if abre == agora else abre


def motivo_de_guardar(conversa: Conversa, *, agora: datetime) -> str:
    """Porque o aviso nao saiu: o modo, a passagem a espera ainda em `bot`, ou a hora."""
    if not conversa.do_humano:
        return MOTIVO_A_JUNTAR if fora_do_silencio(agora) == agora else MOTIVO_DE_NOITE
    return MOTIVO_DA_PASSAGEM if conversa.modo == "bot" else f"modo_{conversa.modo}"


def pedido_do_evento(envelope: Envelope) -> str | None:
    order_id = envelope.payload.get("order_id")
    return order_id if isinstance(order_id, str) and order_id else None


def guardar(
    bd: Any, *, consumidor: str, envelope: Envelope, contact_id: str, conversa: Conversa, agora: datetime
) -> None:
    """Guarda o aviso e di-lo, na transaccao do consumo: nunca ha marca sem aviso."""
    bd.executar(
        SQL_GUARDAR,
        (
            envelope.tenant_id, consumidor, envelope.id, envelope.tipo, pedido_do_evento(envelope),
            contact_id, conversa.id, GUARDADO, motivo_de_guardar(conversa, agora=agora),
            quando_sai(envelope.tipo, agora),
        ),
    )
    acordar(bd, tenant_id=envelope.tenant_id, conversation_id=conversa.id, contact_id=contact_id)


def acordar(bd: Any, *, tenant_id: str, conversation_id: str, contact_id: str) -> None:
    """Manda olhar para o que esta guardado nesta conversa."""
    bd.executar(
        SQL_EMITIR_GUARDADO,
        (tenant_id, conversation_id, f"{tenant_id}:{contact_id}", conversation_id, contact_id),
    )


def ficou_por_avisar(
    cursor: Any, *, consumidor: str, envelope: Envelope, contact_id: str, conversation_id: str
) -> None:
    """Um aviso que nao pode sair em `bot`: a loja ve-o no painel, e a fila de mortos guarda-o."""
    cursor.execute(
        SQL_GUARDAR,
        (
            envelope.tenant_id, consumidor, envelope.id, envelope.tipo, pedido_do_evento(envelope),
            contact_id, conversation_id, POR_AVISAR, MOTIVO_JANELA, None,
        ),
    )


def sem_conversa(bd: Any, *, consumidor: str, envelope: Envelope, contact_id: str) -> None:
    """Um contacto desta loja sem conversa nenhuma (KAM-478): fica a loja por o avisar.

    Repetir a entrega nao cria a conversa, e seis tentativas so enchiam a fila de mortos. Um
    contacto que **nao** e desta loja continua a levantar: e um envelope com defeito, ou forjado.
    """
    escrito = bd.executar(
        SQL_SEM_CONVERSA,
        (consumidor, envelope.id, envelope.tipo, pedido_do_evento(envelope), envelope.tenant_id, contact_id),
    )
    if escrito.contagem != 1:
        raise handlers.ConversaNaoEncontrada("conversa_nao_encontrada")


#: Os tipos que dizem que o pedido esta pago: depois deles, os dados para pagar nao fazem falta.
TIPOS_DE_PAGO: Final = ("order.paid", "payment.confirmed", "payment.manual_confirmed")


#: O aviso que leva o comprovativo da venda (KAM-407).
TIPO_DO_COMPROVATIVO: Final = "order.paid"
ASSUNTO_DO_COMPROVATIVO: Final = "comprovativo"


def _ficam_por_dar(tipo: str) -> list[str]:
    """Os tipos que este aviso **nao** torna escusados, no mesmo pedido.

    A pergunta do artigo em falta e os dados para pagar so os da o aviso deles. O passo da
    preparacao, que pode ser o «pronto para levantar», so o substitui outro passo, ou o fim do pedido.
    E o pagamento que nao fechou (KAM-403), so o pago, ou outro igual: nenhum outro diz quanto falta.
    """
    if tipo in ("order.cancelled", "order.expired"):
        return [TIPO_DA_FALTA]
    if tipo == TIPO_DA_ENTREGA:
        # KAM-408. Ja saiu: a preparacao acabou. O que o pagamento diz continua por dizer, e a resposta da
        # loja a um cancelamento, que vem no tipo da falta, tambem. A falta ja resolvida cala-se ao reler.
        return [TIPO_DA_FALTA, *TIPOS_DE_PAGO, *handlers.TIPOS_DA_REFERENCIA, *handlers.TIPOS_POR_CONCLUIR]
    ficam = [TIPO_DA_FALTA, TIPO_DA_ENTREGA]
    if tipo != TIPO_DA_PREPARACAO:
        ficam.append(TIPO_DA_PREPARACAO)
    if tipo not in TIPOS_DE_PAGO and not handlers.e_de_referencia(tipo):
        ficam += handlers.TIPOS_DA_REFERENCIA
    if tipo not in (*TIPOS_DE_PAGO, *handlers.TIPOS_POR_CONCLUIR):
        ficam += handlers.TIPOS_POR_CONCLUIR
    return ficam


def saiu(
    bd: Any, *, consumidor: str, tenant_id: str, event_id: str, tipo: str, order_id: str | None, excepcao: Any = None
) -> None:
    """Um aviso saiu: ele, e os que ele substitui, deixam de estar por dar.

    O do dinheiro que nao paga o pedido (KAM-554) nao substitui nenhum: nao diz que o pedido se pagou, nem porque
    se cancelou.
    """
    bd.executar(SQL_MUDAR, (ENVIADO, MOTIVO_DA_VOLTA, tenant_id, consumidor, event_id, ENVIADO))
    if order_id is not None and excepcao not in handlers.TEXTOS_DO_EXCEDENTE:
        bd.executar(SQL_SUBSTITUIR, (tenant_id, consumidor, order_id, event_id, _ficam_por_dar(tipo)))


def supressoes_de(bd: Any, *, consumidor: str, tenant_id: str, event_id: str) -> int:
    """Zero num aviso que nunca se guardou, que e quase todos."""
    linhas = bd.executar(SQL_SUPRESSOES, (tenant_id, consumidor, event_id)).linhas
    return int(linhas[0]["supressoes"]) if linhas else 0


def juntar(bd: Any, *, consumidor: str, tenant_id: str, aviso: Aviso, junto_a: str) -> None:
    """Foi dito na mensagem de outro: conta como saido, e substitui o que ele substituia."""
    bd.executar(SQL_JUNTAR, (MOTIVO_DA_VOLTA, junto_a, tenant_id, consumidor, aviso.event_id))
    if aviso.order_id is not None:
        bd.executar(SQL_SUBSTITUIR, (tenant_id, consumidor, aviso.order_id, aviso.event_id, _ficam_por_dar(aviso.tipo)))


def esperar_pela_manha(
    bd: Any, *, consumidor: str, tenant_id: str, event_ids: Iterable[str], agora: datetime
) -> None:
    bd.executar(SQL_ESPERAR, (fora_do_silencio(agora), tenant_id, consumidor, list(event_ids)))


def mudar(bd: Any, *, consumidor: str, tenant_id: str, event_id: str, estado: str, motivo: str) -> None:
    bd.executar(SQL_MUDAR, (estado, motivo, tenant_id, consumidor, event_id, estado))


def anotar(bd: Any, *, consumidor: str, tenant_id: str, event_ids: Iterable[str]) -> None:
    bd.executar(SQL_ANOTAR, (tenant_id, consumidor, list(event_ids)))


def ler_guardados(cursor: Any, *, tenant_id: str, consumidor: str, conversation_id: str) -> tuple[Aviso, ...]:
    """O que esta por dar nesta conversa, com o envelope de cada um. No contexto do *tenant*."""
    cursor.execute(SQL_GUARDADOS, (tenant_id, consumidor, conversation_id))
    avisos: list[Aviso] = []
    for event_id, tipo, order_id, supressoes, com_nota, falta_s in cursor.fetchall():
        cursor.execute(SQL_ENVELOPE_DO_ARQUIVO, (event_id,))
        linha = cursor.fetchone()
        envelope = None if linha is None else ler_envelope(linha[0])
        avisos.append(Aviso(event_id, tipo, order_id, int(supressoes), bool(com_nota), envelope, falta_s))
    return tuple(avisos)


def mensagem_por_responder(cursor: Any, *, tenant_id: str, conversation_id: str) -> bool:
    cursor.execute(SQL_MENSAGEM_POR_RESPONDER, (tenant_id, conversation_id))
    linha = cursor.fetchone()
    return linha is not None and bool(linha[0])


def _e_do_cancelamento(aviso: Aviso) -> bool:
    """A resposta da loja a um cancelamento (KAM-399) viaja no mesmo tipo da falta."""
    return excepcao_de(aviso) in handlers.TEXTOS_DA_DECISAO


def excepcao_de(aviso: Aviso) -> Any:
    """A `excepcao` de um `order.exception`: a falta, a decisao, a mudanca, o prazo e o excedente vem no mesmo tipo."""
    return None if aviso.envelope is None else aviso.envelope.payload.get("excepcao")


def _peso(aviso: Aviso) -> int:
    """A pergunta que prende o pedido primeiro, depois o que o cliente tem de ir fazer."""
    if aviso.tipo == TIPO_DA_ENTREGA:
        return 2 if aviso.envelope is not None and aviso.envelope.payload.get("entrega") == FALHADA else 0
    if aviso.tipo == TIPO_DA_FALTA:
        if excepcao_de(aviso) in handlers.TEXTOS_DO_EXCEDENTE:
            return -1  # KAM-554: depois do «pago» ou do «cancelado» a que se refere
        sem_pergunta = (*handlers.TEXTOS_DA_DECISAO, PRAZO_PROLONGADO)
        return 0 if excepcao_de(aviso) in sem_pergunta else 2
    passo = None if aviso.envelope is None else aviso.envelope.payload.get("preparacao")
    return 1 if aviso.tipo == TIPO_DA_PREPARACAO and passo == PRONTA else 0


def _por_pedido(avisos: Iterable[Aviso]) -> dict[str, list[Aviso]]:
    """Os avisos de cada pedido, do que mais importa ao que menos, e do mais novo ao mais antigo."""
    grupos: dict[str, list[Aviso]] = {}
    for aviso in avisos:
        grupos.setdefault(aviso.order_id or aviso.event_id, []).insert(0, aviso)
    return {pedido: sorted(lista, key=_peso, reverse=True) for pedido, lista in grupos.items()}


Accoes = Callable[[Envelope, LeituraDaEncomenda | None], handlers.AccoesDoEvento]
Ler = Callable[[Envelope], LeituraDaEncomenda]


def _reler(aviso: Aviso, encomenda: LeituraDaEncomenda | None, accoes_de: Accoes) -> handlers.AccoesDoEvento | str:
    """O que este aviso diz **agora**, ou o motivo por que se cala."""
    if aviso.envelope is None:
        return MOTIVO_SEM_ARQUIVO
    estados = handlers.AINDA_E_VERDADE.get(aviso.tipo)
    if aviso.tipo == TIPO_DO_COMPROVATIVO and encomenda is not None and encomenda.comprovativo is not None:
        # KAM-407: o COM so o da enquanto a venda vale, e entregue continua a valer.
        estados = None
    if encomenda is not None and estados is not None and encomenda.estado not in estados:
        return MOTIVO_JA_NAO_E
    accoes = accoes_de(aviso.envelope, encomenda)
    if accoes.cliente is None and accoes.passagem is None:
        return MOTIVO_JA_NAO_E
    return accoes


def _assunto(aviso: Aviso, encomenda: LeituraDaEncomenda | None = None) -> str:
    tipo = aviso.tipo
    if _e_do_cancelamento(aviso):
        return "cancelamento"  # nem cala o «pronto», nem se cala por ele
    if excepcao_de(aviso) in (CORRECCAO_PROPOSTA, PRAZO_PROLONGADO, *handlers.TEXTOS_DO_EXCEDENTE):
        return str(excepcao_de(aviso))  # KAM-411 e KAM-554: cada um diz o que nenhum outro aviso diz
    if tipo == TIPO_DO_COMPROVATIVO and encomenda is not None and encomenda.comprovativo is not None:
        # KAM-407: um «pronto para levantar» diz que o pedido avancou, e nao o que se pagou.
        return ASSUNTO_DO_COMPROVATIVO
    if handlers.e_de_referencia(tipo):
        return "referencia"
    if tipo == TIPO_DA_ENTREGA:
        return "entrega"
    return "por_concluir" if tipo in handlers.TIPOS_POR_CONCLUIR else "pedido"


def _encomenda(grupo: list[Aviso], ler: Ler) -> LeituraDaEncomenda | None:
    com_pedido = next((a.envelope for a in grupo if a.order_id and a.envelope is not None), None)
    return None if com_pedido is None else ler(com_pedido)


def por_sair(avisos: tuple[Aviso, ...], *, de_noite: bool) -> tuple[tuple[Aviso, ...], tuple[Aviso, ...]]:
    """Os que ja podem sair, e os que esperam: os expirados, e o que veio antes no mesmo pedido.

    De dia, quando um dos que se juntam ja pode, vao todos com ele: a espera e do primeiro, e nao
    recomeca a cada pedido que expira. Um aviso mais velho do mesmo pedido nao sai sozinho, porque
    o expirado o substitui; um mais novo (o pago) sai.
    """
    juntam = [a for a in avisos if junta_se(a.tipo)]
    if not de_noite and any((a.falta_s or 0) <= 0 for a in juntam):
        return avisos, ()
    pedidos = {a.order_id: n for n, a in enumerate(avisos) if junta_se(a.tipo)}
    esperam = tuple(
        a for n, a in enumerate(avisos) if junta_se(a.tipo) or (a.order_id and n < pedidos.get(a.order_id, -1))
    )
    return tuple(a for a in avisos if a not in esperam), esperam


def _juntar_os_expirados(envios: list[Envio], ordem: list[str]) -> list[Envio]:
    """Varios pedidos que expiraram dao uma mensagem so, com a chave do mais antigo (KAM-477).

    Um pedido de que a loja ja recebeu uma parte sai sozinho: o aviso dele diz quanto se devolve, e a
    mensagem de todos so diz os numeros (KAM-403).
    """
    grupo = [
        e
        for e in envios
        if junta_se(e.aviso.tipo)
        and e.accoes.cliente is not None
        and (e.pagamento is None or e.pagamento.recebido_minor <= 0)
    ]
    if len(grupo) < 2:
        return envios
    # O mais antigo: um pedido que expire entre uma tentativa e a seguinte nao pode mudar a chave.
    # shortcut: nesse caso o novo conta como dito sem ter ido na mensagem, reve-se se a escrita da
    # resposta passar para a transaccao do consumo.
    leva = min(grupo, key=lambda e: ordem.index(e.aviso.event_id))
    numeros = [e.numero_publico for e in grupo if e.numero_publico]
    ditos = numeros[-TECTO_DOS_JUNTOS:]
    linhas = [f"- {n}" for n in ditos]
    if len(grupo) > len(ditos):
        linhas.append(TEXTO_DE_MAIS_EXPIRADOS.format(quantos=len(grupo) - len(ditos)))
    # O botao so vem com o `KAMBA_REVISAO_DA_ENCOMENDA`, e so de um pedido que ainda se refaz.
    refazer = {b.removeprefix(PREFIXO_DE_REFAZER) for e in grupo for b in e.accoes.cliente.botoes}
    opcoes = tuple(Opcao(f"{PREFIXO_DE_REFAZER}{n}", f"Refazer {n}") for n in ditos if n in refazer)
    texto = "\n".join(
        (TEXTO_DOS_EXPIRADOS, *linhas, TEXTO_DE_REFAZER_UM if opcoes else TEXTO_DE_PEDIR_UM)
    )
    if any(e.pagamento is not None for e in grupo):
        texto = f"{texto}\n\n{TEXTO_DE_QUEM_JA_PAGOU}"
    de_um = leva.accoes.cliente
    cliente = Notificacao(
        contact_id=de_um.contact_id,
        conversation_id=de_um.conversation_id,
        texto=texto,
        template=de_um.template,
        opcoes=opcoes,
        efeito=True,
        so_na_janela=True,
    )
    # KAM-553: ligada, cada aviso ja traz a mensagem dele, e esta diz os numeros de todos.
    modelo = None if de_um.so_na_janela or not de_um.parametros else modelo_dos_expirados(ditos, len(grupo))
    if modelo is not None:
        cliente = com_modelo(cliente, modelo)
    junto = Envio(
        leva.aviso,
        handlers.AccoesDoEvento(cliente=cliente, dono_por=leva.accoes.dono_por),
        juntos=tuple(e.aviso for e in grupo if e is not leva),
    )
    return [junto if e is leva else e for e in envios if e is leva or e not in grupo]


def _envio_do_pedido(
    grupo: list[Aviso], *, ler: Ler, accoes_de: Accoes
) -> tuple[list[Envio], list[tuple[Aviso, str]]]:
    envios: list[Envio] = []
    calados: list[tuple[Aviso, str]] = []
    encomenda = _encomenda(grupo, ler)
    #: O que ja sai deste pedido. Os dados para pagar, e o que falta pagar, vao a parte: nenhum
    #: outro aviso os leva.
    escolhidos: set[str] = set()
    for aviso in grupo:
        assunto = _assunto(aviso, encomenda)
        if assunto in escolhidos:
            calados.append((aviso, MOTIVO_SUBSTITUIDO))
            continue
        relido = _reler(aviso, encomenda, accoes_de)
        if isinstance(relido, str):
            calados.append((aviso, relido))
        elif relido.passagem is not None and aviso.com_nota:
            # Uma falta sem opcoes passaria a conversa a um colega, e um colega ja a teve.
            calados.append((aviso, MOTIVO_COM_O_COLEGA))
        else:
            numero, pagamento = (None, None) if encomenda is None else (encomenda.numero_publico, encomenda.pagamento)
            # O comprovativo sai primeiro: depois do «pronto», lia-se fora de ordem, e o `saiu` dele calava-o.
            onde = 0 if assunto == ASSUNTO_DO_COMPROVATIVO else len(envios)
            envios.insert(onde, Envio(aviso, relido, numero_publico=numero, pagamento=pagamento))
            escolhidos.add(assunto)
    return envios, calados


def planear_envio(
    avisos: tuple[Aviso, ...], *, ler: Ler, accoes_de: Accoes, de_noite: tuple[str, ...] = (), por_juntar: bool = False
) -> Plano:
    """Um aviso por pedido, o que ainda for verdade; os outros calam-se, com o motivo.

    Um pedido que nao se consegue ler fica como estava, e nao prende os dos outros.
    """
    envios: list[Envio] = []
    calados: list[tuple[Aviso, str]] = []
    falhados: list[Aviso] = []
    erro: Exception | None = None
    for grupo in _por_pedido(avisos).values():
        try:
            do_pedido = _envio_do_pedido(grupo, ler=ler, accoes_de=accoes_de)
        except Exception as falha:  # noqa: BLE001 — quem chama decide se se repete
            falhados += grupo
            erro = erro or falha
            continue
        envios += do_pedido[0]
        calados += do_pedido[1]
    # Uma passagem tira a conversa ao assistente: vai no fim, para os outros avisos sairem antes.
    envios = _juntar_os_expirados(envios, [a.event_id for a in avisos])
    envios.sort(key=lambda e: e.accoes.passagem is not None)
    return Plano(
        envios=tuple(envios), calados=tuple(calados), falhados=tuple(falhados), erro=erro,
        de_noite=de_noite, por_juntar=por_juntar,
    )


def _texto_da_nota(aviso: Aviso, accoes: handlers.AccoesDoEvento, encomenda: LeituraDaEncomenda | None) -> str:
    linhas: list[str] = []
    fim: list[str] = []
    if handlers.e_de_referencia(aviso.tipo):
        # Os numeros so vao na mensagem ao cliente.
        linhas.append(NOTA_DA_REFERENCIA)
    elif accoes.passagem is not None:
        mensagem = accoes.passagem.mensagem
        for fim_da_passagem in (TEXTOS_DA_PREPARACAO["falta_colega"], TEXTOS_DA_ENTREGA_FEITA["passa_ao_colega"]):
            mensagem = mensagem.removesuffix(fim_da_passagem).rstrip()
        linhas.append(mensagem)
        if aviso.tipo == TIPO_DA_INCERTA:
            linhas.append(accoes.passagem.resumo)  # KAM-440: a chave, para o colega a procurar
        fim.append(NOTA_SEM_SAIDAS)
    elif accoes.cliente is not None:
        linhas.append(accoes.cliente.texto)
        saidas = [o.rotulo for o in accoes.cliente.opcoes if o.id != COLEGA]
        saidas += [titulo_do_botao(b) for b in accoes.cliente.botoes]
        if saidas:
            fim.append(NOTA_DAS_SAIDAS.format(saidas=", ".join(f"«{s}»" for s in saidas)))
    numero = None if encomenda is None else encomenda.numero_publico
    if numero and numero not in "\n".join(linhas):
        linhas.append(NOTA_DO_PEDIDO.format(numero_publico=numero))
    return "\n".join((*linhas, *fim))


def planear_nota(avisos: tuple[Aviso, ...], *, ler: Ler, accoes_de: Accoes, ultima: bool = False) -> Plano:
    """Uma nota com o que o colega ainda nao sabe. O que ja nao e verdade cala-se ja aqui.

    Na `ultima` tentativa, um pedido que nao se le vai na nota por dizer: o colega ve-o no painel.
    """
    textos: list[str] = []
    anotados: list[str] = []
    calados: list[tuple[Aviso, str]] = []
    falhados: list[Aviso] = []
    erro: Exception | None = None
    for grupo in _por_pedido(a for a in avisos if not a.com_nota).values():
        try:
            encomenda = _encomenda(grupo, ler)
            relidos = [(aviso, _reler(aviso, encomenda, accoes_de)) for aviso in reversed(grupo)]
            do_pedido = [
                (aviso, _texto_da_nota(aviso, relido, encomenda))
                for aviso, relido in relidos
                if not isinstance(relido, str)
            ]
        except Exception as falha:  # noqa: BLE001 — quem chama decide se se repete
            if ultima:
                textos.append(NOTA_POR_LER)
                anotados += (aviso.event_id for aviso in grupo)
            else:
                falhados += grupo
                erro = erro or falha
            continue
        calados += ((aviso, relido) for aviso, relido in relidos if isinstance(relido, str))
        textos += (texto for _, texto in do_pedido)
        anotados += (aviso.event_id for aviso, _ in do_pedido)
    if not textos:
        return Plano(calados=tuple(calados), falhados=tuple(falhados), erro=erro)
    nota = "\n\n".join((NOTA_ABERTURA, *textos, NOTA_FECHO))
    return Plano(
        calados=tuple(calados), nota=nota[:TECTO_DA_NOTA], anotados=tuple(anotados),
        falhados=tuple(falhados), erro=erro,
    )


def ha_um_colega(conversa: Conversa) -> bool:
    return conversa.modo == MODO_HUMANO or (conversa.modo == "bot" and conversa.handoff_a_espera)


#: A rota da nota no anfitriao do HND, a do `/internal/rascunho`.
ROTA_DA_NOTA: Final = "/internal/nota"


class NotaPeloHnd:
    """A nota privada na conversa do colega, pela rede interna, como o `ProvedorDoHnd`.

    Devolve `False` se nao ha conversa aberta com um colega: nao se repete, e o aviso continua
    guardado. Uma falha levanta `HandoffIndisponivel`, e a entrega segue a escada.
    """

    __slots__ = ("_url", "_credencial", "_transporte")

    def __init__(
        self, *, base: str, credencial: Callable[[], str], transporte: Transporte | None = None
    ) -> None:
        self._url = base.rstrip("/") + ROTA_DA_NOTA
        self._credencial = credencial
        self._transporte = _transporte_httpx if transporte is None else transporte

    def __call__(self, *, tenant_id: str, conversation_id: str, texto: str) -> bool:
        try:
            credencial = self._credencial()
        except Exception as erro:  # noqa: BLE001 — o cofre em falha e uma nota por entregar
            raise HandoffIndisponivel("nota_sem_credencial") from erro
        estado, corpo = self._transporte(
            self._url,
            {"x-kamba-interno": credencial},
            {"tenant_id": tenant_id, "conversation_id": conversation_id, "texto": texto},
            TIMEOUT_DO_HND_S,
        )
        if estado != 200:
            raise HandoffIndisponivel(f"nota_{estado}")
        return corpo.get("saiu") is True
