"""A encomenda de um evento, lida no COM: o contacto e a cobranca emitida (KAM-284).

E a forma **7A** do KAM-277 (decisao do fundador de 2026-12-01): o
`payment.reference_issued` acorda o AGR, e a entidade, a referencia, o valor, o
prazo e o contacto leem-se no COM, pela rota `/internal/order-payment-reference`,
e nao do *payload*. O contrato do evento nao tem a entidade, e o valor dele
ninguem o confere (divida 200); a cobranca e a fonte (ADR-007).

## Duas portas, uma leitura

* `PortaDaEncomenda.ler` devolve a encomenda inteira — o estado, o `contact_id`
  e a cobranca emitida, se houver. E o que o *handler* da referencia precisa
  para decidir (adiar, mandar, ou nao mandar) e para escrever os numeros;
* a mesma classe e a `PortaDeContacto` do KAM-038 para os eventos cujo
  agregado e uma encomenda (`order.paid`, `order.expired`): o `contact_id` sai
  da mesma leitura, **sem telefone** (ADR-010). Os outros agregados (`booking`)
  continuam por resolver, com o credor que ja tinham.

## O que falhar sobe, e segue a escada do §6.4

Um COM em baixo, uma encomenda que o COM nao ve e uma resposta fora da forma
levantam `EncomendaPorLer`, que **e** um `ContactoPorResolver`: sem a leitura nao
se sabe a quem falar, e a entrega e tentada outra vez, ate a DLQ. Nao se confunde
com «a conversa nao existe» (`conversa_nao_encontrada`, no `accoes_de`): o codigo
da excepcao diz qual das duas e.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

from kamba_core.eventos.falha import SERVICO_INDISPONIVEL, SERVICO_RECUSOU

from .. import pagamento_por_concluir
from ..pagamento_por_concluir import PagamentoPorConcluir
from ..tls.correccao import Correccao, RespostaDaCorreccao, ler_correccao, ler_resposta_da_correccao
from ..tls.comprovativo import texto_do_comprovativo
from ..tls.saida_da_encomenda import LeituraDaEntrega, RespostaDoNovoDia, ler_entrega, ler_resposta_do_dia
from ..tls.preparacao import LeituraDaPreparacao, ler_preparacao
from .handlers import ContactoPorResolver

#: A rota do COM (KAM-284). Sem telefone na resposta.
ROTA_DA_REFERENCIA: Final = "/internal/order-payment-reference"

#: A rota em que o cliente escolhe o que fazer com um artigo em falta (KAM-406).
ROTA_DA_FALTA: Final = "/internal/resolve-missing-item"

#: A rota em que o cliente escolhe o novo dia de uma entrega que falhou (KAM-408).
ROTA_DO_NOVO_DIA: Final = "/internal/reschedule-delivery"

#: A rota em que o cliente diz se recebeu (KAM-675).
ROTA_DO_RECEBEU: Final = "/internal/confirm-receipt"

#: A rota em que o cliente responde a mudanca que a loja propos (KAM-411).
ROTA_DA_CORRECCAO: Final = "/internal/answer-correction"

#: O tecto da leitura, em milissegundos. *Proposta*: e uma leitura de uma linha
#: por chave primaria, e o consumo repete-se pela escada se o COM demorar mais.
TECTO_DA_LEITURA_MS: Final = 2_000

#: O agregado que o COM resolve. Os outros nao sao dele.
AGREGADO_DA_ENCOMENDA: Final = "order"


class EncomendaPorLer(ContactoPorResolver):
    """A leitura no COM nao deu uma resposta utilizavel. Ver a *docstring* do modulo."""

    codigo_da_falha: str | None = SERVICO_RECUSOU


class EncomendaSemResposta(EncomendaPorLer):
    """O COM nao respondeu, em vez de responder outra coisa (KAM-456)."""

    codigo_da_falha = SERVICO_INDISPONIVEL


class EncomendaPorPedir(EncomendaPorLer):
    """O pedido falhou deste lado, sem ser a rede: a causa e a da cadeia (KAM-456)."""

    codigo_da_falha = None


@dataclass(frozen=True, slots=True)
class DadosBancarios:
    """Para onde se transfere, escrito pelo dono no painel (KAM-402)."""

    banco: str
    titular: str
    iban: str


def _dados_bancarios(corpo: Any) -> DadosBancarios | None:
    """Os tres, ou `None`. Um COM anterior nao os traz."""
    if not isinstance(corpo, Mapping):
        return None
    tres = [corpo.get(c) for c in ("banco", "titular", "iban")]
    if not all(isinstance(v, str) and v.strip() for v in tres):
        return None
    return DadosBancarios(*tres)


@dataclass(frozen=True, slots=True)
class Cobranca:
    """A cobranca emitida: os quatro numeros da mensagem e a chave que os prova."""

    charge_id: str
    #: `None` numa conta sem entidade: a referencia nao se manda sem ela.
    entidade: str | None
    #: `None` so na cobranca manual (KAM-318), que nao tem referencia.
    referencia: str | None
    valor_minor: int
    currency: str
    #: O `valid_until` da cobranca, ISO UTC.
    valida_ate: str
    #: KAM-318. Uma resposta sem `provider` e a de um COM anterior: nao e manual.
    provider: str | None = None
    #: A chave do *ledger* da manual e `<charge_id>#<tentativa>` (`0029`).
    tentativa: int = 1
    #: As `manual_instrucoes` da conta. `None` (ou so espacos) nao se manda.
    instrucoes: str | None = None
    #: KAM-400. `cod` e numerario. `None` num COM anterior.
    metodo: str | None = None
    #: KAM-401. O numerario expira na hora do `valida_ate`, e por isso diz-se ao cliente.
    numerario_com_prazo: bool = False
    #: KAM-402. Com eles, as `instrucoes` nao se mandam: podiam dizer outra conta.
    dados_bancarios: DadosBancarios | None = None

    @property
    def manual(self) -> bool:
        return self.referencia is None


#: KAM-400. O `metodo` da cobranca de cada meio, como o PAY o grava (`services/pay/src/emissao.ts`).
METODO_DO_MEIO: Final = {
    "transferencia": "manual",
    "multicaixa_express": "referencia",
    "numerario_loja": "cod",
    "numerario_entrega": "cod",
}


@dataclass(frozen=True, slots=True)
class LeituraDaEncomenda:
    """O que o COM devolveu sobre uma encomenda, com o instante da leitura."""

    order_id: str
    estado: str
    contact_id: str
    cobranca: Cobranca | None
    #: O instante da leitura, na base do COM: o `retrieved_at` dos *facts*.
    lido_em: str
    #: O `{numero_publico}` do aviso do manual (KAM-318).
    numero_publico: str | None = None
    #: KAM-400. O meio que o cliente escolheu, e o que se recebeu dele, em centimos de AOA.
    #: `None` num COM anterior, ou quando nao os ha.
    meio_pagamento: str | None = None
    pago_minor: int | None = None
    #: KAM-403. Em que ponto esta o pagamento que ainda nao fechou, so com a flag dele. Quando ha
    #: o que tentar outra vez, a `cobranca` ja traz o valor **em falta** e o prazo novo.
    pagamento: PagamentoPorConcluir | None = None
    #: KAM-407. O comprovativo da venda, ja escrito, so com a flag dele e numa encomenda paga.
    comprovativo: str | None = None
    #: KAM-406. `None` se a preparacao nao comecou, ou com a flag do COM desligada.
    preparacao: LeituraDaPreparacao | None = None
    #: KAM-408. `None` se ainda nao saiu nem se levantou, ou com a flag do COM desligada.
    saida: LeituraDaEntrega | None = None
    #: KAM-411. A mudanca que a loja propos e espera pelo cliente. `None` sem ela.
    correccao: Correccao | None = None
    #: KAM-432. A loja aceitou-a antes de se cobrar.
    aceite_pela_loja: bool = False

    @property
    def cobranca_do_meio(self) -> bool:
        """Se a cobranca e do meio que a encomenda tem agora (KAM-400).

        Entre a escolha do cliente e a troca da cobranca ha uns segundos em que a que existe e a
        do meio antigo: os dados dela ja nao se mandam, porque se vao anular.
        """
        cobranca = self.cobranca
        if cobranca is None or cobranca.metodo is None or self.meio_pagamento is None:
            return True
        return METODO_DO_MEIO.get(self.meio_pagamento) == cobranca.metodo


class PortaDaEncomenda(Protocol):
    """`(tenant, order_id) -> LeituraDaEncomenda`. Levanta `EncomendaPorLer`."""

    def ler(self, *, tenant_id: str, order_id: str, event_id: str) -> LeituraDaEncomenda: ...


class EncomendaPorLigar:
    """A porta por omissao: levanta, pela razao do `ContactoPorLigar`."""

    __slots__ = ()

    def ler(self, *, tenant_id: str, order_id: str, event_id: str) -> LeituraDaEncomenda:
        raise EncomendaSemResposta("com_por_ligar")


@dataclass(frozen=True, slots=True)
class _CtxDoEvento:
    """O que o `ClienteDoCom.chamar` le de um contexto: o tenant, a vertical e o fio.

    O `turn_id` e o `event_id`: e o fio que liga a leitura ao evento que a pediu,
    na reconciliacao, como o `turn_id` liga uma tool ao turno.
    """

    tenant_id: str
    vertical: str
    turn_id: str


def _texto(corpo: Mapping[str, Any], campo: str) -> str:
    valor = corpo.get(campo)
    if not isinstance(valor, str) or not valor:
        raise EncomendaPorLer(f"resposta_sem_{campo}")
    return valor


def _cobranca(
    corpo: Any, numerario_com_prazo: bool, pagamento: PagamentoPorConcluir | None = None
) -> Cobranca | None:
    if corpo is None:
        return None
    if not isinstance(corpo, Mapping):
        raise EncomendaPorLer("resposta_sem_cobranca")
    entidade = corpo.get("entidade")
    if entidade is not None and (not isinstance(entidade, str) or not entidade):
        raise EncomendaPorLer("resposta_sem_entidade")
    valor = corpo.get("valorMinor")
    # O `bigint` do COM chega como cadeia (`semBigInt`); um `bool` nao e valor.
    if isinstance(valor, str) and valor.isdigit():
        valor_minor = int(valor)
    elif isinstance(valor, int) and not isinstance(valor, bool) and valor >= 0:
        valor_minor = valor
    else:
        raise EncomendaPorLer("resposta_sem_valorMinor")
    provider = corpo.get("provider")
    # KAM-318: so a manual vem sem referencia; as outras continuam a exigi-la.
    manual = provider == "manual"
    tentativa = corpo.get("tentativa", 1)
    if isinstance(tentativa, bool) or not isinstance(tentativa, int) or tentativa < 1:
        raise EncomendaPorLer("resposta_sem_tentativa")
    instrucoes = corpo.get("instrucoes")
    valida_ate = _texto(corpo, "validaAte")
    if pagamento is not None and pagamento.situacao in pagamento_por_concluir.A_TENTAR:
        # KAM-403: o que ainda falta, e o dia a mais que a resposta da loja deu.
        valor_minor, valida_ate = pagamento.falta_minor, pagamento.tentar_ate
    return Cobranca(
        charge_id=_texto(corpo, "chargeId"),
        entidade=entidade,
        referencia=None if manual else _texto(corpo, "referencia"),
        valor_minor=valor_minor,
        currency=_texto(corpo, "currency"),
        valida_ate=valida_ate,
        provider=provider if isinstance(provider, str) else None,
        tentativa=tentativa,
        instrucoes=instrucoes if isinstance(instrucoes, str) else None,
        metodo=corpo["metodo"] if isinstance(corpo.get("metodo"), str) else None,
        numerario_com_prazo=numerario_com_prazo,
        dados_bancarios=_dados_bancarios(corpo.get("dadosBancarios")) if manual else None,
    )


def _pago(corpo: Any) -> int | None:
    """O valor recebido. O que nao venha em digitos e em AOA nao se diz ao cliente."""
    if not isinstance(corpo, Mapping) or corpo.get("currency") != "AOA":
        return None
    valor = corpo.get("valorMinor")
    return int(valor) if isinstance(valor, str) and valor.isascii() and valor.isdigit() else None


def _meio_da_paga(comprovativo: Any, meio: str | None) -> str | None:
    """O meio que o cliente escolheu, se foi por ele que pagou (KAM-407)."""
    if meio is None or not isinstance(comprovativo, Mapping):
        return None
    return meio if METODO_DO_MEIO.get(meio) == comprovativo.get("metodo") else None


def ler_resposta(
    corpo: Mapping[str, Any],
    order_id: str,
    *,
    numerario_com_prazo: bool = False,
    incompletos: bool = False,
    comprovativo: bool = False,
    aviso: Callable[[str], None] | None = None,
) -> LeituraDaEncomenda:
    """O `valor` da rota, na forma da `LeituraDaEncomenda`. Levanta `EncomendaPorLer`.

    **A encomenda devolvida tem de ser a pedida.** Uma resposta sobre outra
    encomenda e um COM a responder outra coisa, e mandar a referencia dela a este
    cliente era falar do pagamento de uma pessoa a outra.
    """
    pagamento = pagamento_por_concluir.ler(corpo.get("pagamento")) if incompletos else None
    numero_publico = corpo["numeroPublico"] if isinstance(corpo.get("numeroPublico"), str) else None
    meio = corpo["meioPagamento"] if isinstance(corpo.get("meioPagamento"), str) else None
    pago_minor, lido_em = _pago(corpo.get("pago")), _texto(corpo, "lidoEm")
    leitura = LeituraDaEncomenda(
        order_id=_texto(corpo, "orderId"),
        estado=_texto(corpo, "estado"),
        contact_id=_texto(corpo, "contactId"),
        cobranca=_cobranca(corpo.get("cobranca"), numerario_com_prazo, pagamento),
        lido_em=lido_em,
        numero_publico=numero_publico,
        meio_pagamento=meio,
        pago_minor=pago_minor,
        comprovativo=texto_do_comprovativo(
            corpo.get("comprovativo"),
            numero_publico=numero_publico,
            pago_minor=pago_minor,
            meio=_meio_da_paga(corpo.get("comprovativo"), meio),
            lido_em=lido_em,
            aviso=aviso,
        )
        if comprovativo
        else None,
        pagamento=pagamento,
        preparacao=ler_preparacao(corpo.get("preparacao")),
        saida=ler_entrega(corpo.get("saida")),
        correccao=ler_correccao(corpo.get("correccao")),
        aceite_pela_loja=corpo.get("aceitePelaLoja") is True,
    )
    if leitura.order_id.lower() != order_id.lower():
        raise EncomendaPorLer("resposta_de_outra_encomenda")
    return leitura


class EncomendaPeloCom:
    """As duas portas pela API interna do COM (`tls/com.py`).

    E o mesmo `ClienteDoCom` das tools de comercio: o mesmo segredo, os mesmos
    cabecalhos, e a mesma traducao de erros. O actor e `agente`, que e o unico
    que a rota aceita.
    """

    __slots__ = ("_cliente", "_tecto_ms", "_numerario_com_prazo", "_incompletos", "_comprovativo", "_aviso")

    #: A «vertical» do contexto: nao ha grafo nenhum, e o actor diz-o.
    VERTICAL: Final = "eventos"

    def __init__(
        self,
        cliente: Any,
        tecto_ms: int = TECTO_DA_LEITURA_MS,
        *,
        numerario_com_prazo: bool = False,
        incompletos: bool = False,
        comprovativo: bool = False,
        aviso: Callable[[str], None] | None = None,
    ) -> None:
        self._cliente = cliente
        self._tecto_ms = tecto_ms
        #: KAM-401: a flag `KAMBA_NUMERARIO`, a mesma do `pay`, que e quem as expira.
        self._numerario_com_prazo = numerario_com_prazo
        #: KAM-403: a flag `KAMBA_PAGAMENTOS_INCOMPLETOS`, a mesma do `pay`.
        self._incompletos = incompletos
        #: KAM-407: a flag `KAMBA_COMPROVATIVO_DA_VENDA`, e o registo do que nao se escreveu.
        self._comprovativo = comprovativo
        self._aviso = aviso

    def ler(self, *, tenant_id: str, order_id: str, event_id: str) -> LeituraDaEncomenda:
        import httpx

        from ..tls.erros import UPSTREAM_DOWN, UPSTREAM_TIMEOUT
        from ..tls.especificacoes import ErroDeBackend

        ctx = _CtxDoEvento(tenant_id=tenant_id, vertical=self.VERTICAL, turn_id=event_id)
        try:
            corpo = self._cliente.chamar(
                ROTA_DA_REFERENCIA, ctx, {"order_id": order_id}, self._tecto_ms
            )
        except ErroDeBackend as erro:
            # O codigo do COM vai no motivo, e nada mais: nem o corpo nem o id.
            em_baixo = erro.codigo in (UPSTREAM_DOWN, UPSTREAM_TIMEOUT) and not erro.respondeu
            classe = EncomendaSemResposta if em_baixo else EncomendaPorLer
            raise classe(f"com_{erro.codigo}") from erro
        except Exception as erro:  # noqa: BLE001 — o transporte, a rede, um JSON partido
            da_rede = isinstance(erro, (OSError, httpx.TransportError))
            raise (EncomendaSemResposta if da_rede else EncomendaPorPedir)(
                "com_indisponivel"
            ) from erro
        return ler_resposta(
            corpo,
            order_id,
            numerario_com_prazo=self._numerario_com_prazo,
            incompletos=self._incompletos,
            comprovativo=self._comprovativo,
            aviso=self._aviso,
        )

    def escolher_saida(
        self, *, tenant_id: str, contact_id: str, falta_id: str, saida: str, turn_id: str
    ) -> tuple[str | None, str | None]:
        """A escolha do cliente num artigo em falta (KAM-406): `(motivo da recusa, numero do pedido)`.

        O motivo e `None` quando ficou registada. Repetir o mesmo toque responde como da primeira vez. Uma avaria levanta.
        """
        corpo = self._cliente.chamar(
            ROTA_DA_FALTA,
            _CtxDoEvento(tenant_id=tenant_id, vertical="vendedor", turn_id=turn_id),
            {"falta_id": falta_id, "contact_id": contact_id, "saida": saida},
            self._tecto_ms,
        )
        numero = corpo.get("numeroPublico")
        pedido = numero if isinstance(numero, str) else None
        if corpo.get("feito") is True:
            return None, pedido
        motivo = corpo.get("motivo")
        if not isinstance(motivo, str):
            raise EncomendaPorLer("resposta_sem_motivo")
        return motivo, pedido

    def escolher_dia(
        self, *, tenant_id: str, contact_id: str, order_id: str, dia: str, periodo: str, turn_id: str
    ) -> RespostaDoNovoDia:
        """O novo dia de uma entrega que falhou (KAM-408). Repetir o toque responde o mesmo. Uma avaria levanta."""
        corpo = self._cliente.chamar(
            ROTA_DO_NOVO_DIA,
            _CtxDoEvento(tenant_id=tenant_id, vertical="vendedor", turn_id=turn_id),
            {"order_id": order_id, "contact_id": contact_id, "dia": dia, "periodo": periodo},
            self._tecto_ms,
        )
        resposta = ler_resposta_do_dia(corpo)
        if resposta is None:
            raise EncomendaPorLer("resposta_sem_desfecho")
        return resposta

    def responder_se_recebeu(
        self, *, tenant_id: str, contact_id: str, order_id: str, recebeu: bool, turn_id: str
    ) -> bool:
        """A resposta ao «Recebeu o seu pedido?» (KAM-675). `False` se a loja ja nao o da por entregue.

        Repetir o toque responde o mesmo. Uma avaria levanta: nunca se diz que ficou registado sem ter ficado.
        """
        corpo = self._cliente.chamar(
            ROTA_DO_RECEBEU,
            _CtxDoEvento(tenant_id=tenant_id, vertical="vendedor", turn_id=turn_id),
            {"order_id": order_id, "contact_id": contact_id, "recebeu": recebeu},
            self._tecto_ms,
        )
        if corpo.get("feito") is True and corpo.get("recebeu") is recebeu:
            return True
        if corpo.get("feito") is False and corpo.get("motivo") == "ainda_nao_entregue":
            return False
        raise EncomendaPorLer("resposta_sem_desfecho")

    def responder_correccao(
        self, *, tenant_id: str, contact_id: str, correccao_id: str, aceite: bool, turn_id: str
    ) -> RespostaDaCorreccao | None:
        """A resposta do cliente a uma mudanca (KAM-411). `None` se nao e deste contacto, ou nao existe.

        Repetir o toque responde o mesmo. Uma avaria levanta.
        """
        from ..tls.erros import NOT_FOUND
        from ..tls.especificacoes import ErroDeBackend

        try:
            corpo = self._cliente.chamar(
                ROTA_DA_CORRECCAO,
                _CtxDoEvento(tenant_id=tenant_id, vertical="vendedor", turn_id=turn_id),
                {"correccao_id": correccao_id, "contact_id": contact_id, "aceite": aceite},
                self._tecto_ms,
            )
        except ErroDeBackend as erro:
            if erro.codigo == NOT_FOUND:
                return None
            raise
        resposta = ler_resposta_da_correccao(corpo)
        if resposta is None:
            raise EncomendaPorLer("resposta_sem_desfecho")
        return resposta

    def contacto_de(self, agregado_tipo: str, agregado_id: str, *, tenant_id: str) -> str:
        """A `PortaDeContacto` do KAM-038, para os agregados `order`."""
        if agregado_tipo != AGREGADO_DA_ENCOMENDA:
            raise ContactoPorResolver(f"contacto_por_resolver_{agregado_tipo}")
        # O `event_id` nao chega a esta porta; o fio fica o proprio agregado.
        return self.ler(tenant_id=tenant_id, order_id=agregado_id, event_id=agregado_id).contact_id
