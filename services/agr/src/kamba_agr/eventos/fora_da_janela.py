"""Os avisos do pedido fora das 24 horas (KAM-553).

Passadas 24 horas desde a ultima mensagem do cliente, so sai uma mensagem-modelo aprovada na conta
da loja. Os textos aprovados pelo fundador a 2026-12-28 vivem no `modelos_da_meta/catalogo.ts`; aqui
esta **que aviso leva qual**, e os valores que cada um pede, pela ordem do texto.

O nome nao se deriva do tipo do evento: o `order.exception` traz cinco avisos, e a preparacao so tem
mensagem no «pronto para levantar». O que nao esta neste mapa fica como estava: fora das 24 horas nao
sai, e a loja ve no painel que o cliente esta por avisar.

**O botao nao se escreve aqui.** Poe-no o consumidor do envio, do catalogo, com o numero do pedido, que
e sempre o primeiro valor. **Os numeros vem da leitura no COM**, e nunca do *payload* do evento.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from ..tls.correccao import CORRECCAO_PROPOSTA, PRAZO_PROLONGADO
from ..tls.preparacao import MOTIVO_DA_FALTA, PRONTA, TIPO_DA_FALTA, TIPO_DA_PREPARACAO
from ..tls.saida_da_encomenda import EM_TRANSITO, FALHADA, TIPO_DA_ENTREGA
from .notificacao import Notificacao

if TYPE_CHECKING:
    from .encomenda import LeituraDaEncomenda
    from .envelope import Envelope

#: Os que so precisam do numero do pedido, pelo tipo do evento.
_PELO_TIPO: Final[Mapping[str, str]] = {
    "order.paid": "order_paid",
    "order.expired": "order_expired",
    "order.cancelled": "order_cancelled",
}
#: O `order.exception`, pela `excepcao`. O dinheiro que entrou a mais (KAM-554) nao tem mensagem.
_PELA_EXCEPCAO: Final[Mapping[Any, str]] = {
    MOTIVO_DA_FALTA: "order_artigo_em_falta",
    "cancelamento_aceite": "order_cancelamento_aceite",
    "cancelamento_recusado": "order_cancelamento_recusado",
    CORRECCAO_PROPOSTA: "order_correccao_proposta",
    PRAZO_PROLONGADO: "order_prazo_prolongado",
}
#: O passo da entrega. O «entregue» nao pede nada ao cliente.
_PELA_ENTREGA: Final[Mapping[Any, str]] = {EM_TRANSITO: "order_em_transito", FALHADA: "order_entrega_falhada"}

#: O meio que se paga ao levantar ou ao receber: as instrucoes dele nao tem mensagem.
_EM_NUMERARIO: Final = "cod"

#: Quantos valores leva cada mensagem. Um ensaio confronta-o com o catalogo.
VALORES: Final[Mapping[str, int]] = {
    **dict.fromkeys((*_PELO_TIPO.values(), *_PELA_EXCEPCAO.values(), *_PELA_ENTREGA.values()), 1),
    "order_pronta_para_levantar": 1,
    "order_prazo_prolongado": 2,
    "payment_not_completed": 2,
    "payment_reference_issued": 3,
}


@dataclass(frozen=True, slots=True)
class Modelo:
    """A mensagem-modelo de um aviso, com os valores ja escritos."""

    nome: str
    valores: tuple[str, ...]


def modelo_do_aviso(envelope: Envelope, encomenda: LeituraDaEncomenda | None) -> Modelo | None:
    """A mensagem deste aviso, ou `None` se nao tem nenhuma, ou se falta um valor dela.

    Chama-se so depois de o *handler* confirmar que o aviso ainda e verdade.
    """
    from ..validador.normalizacao import kz_display
    from ..validador.render import datahora_display

    if encomenda is None or not encomenda.numero_publico:
        return None
    numero, cobranca = encomenda.numero_publico, encomenda.cobranca
    if envelope.tipo == "payment.reference_issued":
        if cobranca is None or cobranca.metodo == _EM_NUMERARIO:
            return None
        valores = (numero, kz_display(cobranca.valor_minor), datahora_display(cobranca.valida_ate))
        return Modelo("payment_reference_issued", valores)
    if envelope.tipo == "payment.not_completed":
        if encomenda.pagamento is None:
            return None
        return Modelo("payment_not_completed", (numero, datahora_display(encomenda.pagamento.tentar_ate)))
    if envelope.tipo == TIPO_DA_PREPARACAO:
        lida = encomenda.preparacao
        vai_buscar = lida is not None and lida.estado == PRONTA and lida.entrega_modo == "levantamento"
        return Modelo("order_pronta_para_levantar", (numero,)) if vai_buscar else None
    if envelope.tipo == TIPO_DA_FALTA:
        excepcao = envelope.payload.get("excepcao")
        nome = _PELA_EXCEPCAO.get(excepcao)
        if excepcao == PRAZO_PROLONGADO:
            return None if cobranca is None else Modelo(nome, (numero, datahora_display(cobranca.valida_ate)))
    elif envelope.tipo == TIPO_DA_ENTREGA:
        nome = None if encomenda.saida is None else _PELA_ENTREGA.get(encomenda.saida.estado)
    else:
        nome = _PELO_TIPO.get(envelope.tipo)
    return None if nome is None else Modelo(nome, (numero,))


def modelo_dos_expirados(numeros: Sequence[str], quantos: int) -> Modelo | None:
    """A mensagem de varios pedidos que expiraram juntos (KAM-477): `quantos` ao todo, com os `numeros` ditos."""
    if not numeros:
        return None
    *antes, ultimo = [*numeros] if quantos <= len(numeros) else [*numeros, f"mais {quantos - len(numeros)}"]
    return Modelo("order_expired", (f"{', '.join(antes)} e {ultimo}" if antes else ultimo,))


def com_modelo(notificacao: Notificacao, modelo: Modelo) -> Notificacao:
    """A mesma notificacao, com o que sai se a janela estiver fechada.

    Campo a campo: a politica do KAM-112 recusa a copia da biblioteca em toda a fonte do AGR.
    """
    return Notificacao(
        contact_id=notificacao.contact_id,
        conversation_id=notificacao.conversation_id,
        texto=notificacao.texto,
        template=modelo.nome,
        parametros=modelo.valores,
        botoes=notificacao.botoes,
        opcoes=notificacao.opcoes,
        efeito=notificacao.efeito,
    )
