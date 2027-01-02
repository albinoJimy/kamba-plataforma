"""As encomendas por concluir de um contacto, lidas no COM (KAM-409; o KAM-460 usa a mesma).

E uma **porta** das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama, e quem
decide quando se le e o no. Le `/internal/list-orders` com `nao_concluidas`, que filtra na base:
uma encomenda em aberto atras de vinte concluidas tem de chegar.

**O contacto confere-se outra vez aqui**, como no `get_order_status` do `tls/com.py`: o COM filtra
pelo `contact_id` do corpo, e uma linha de outro contacto deita fora a leitura inteira em vez de
sair ao cliente errado.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from . import pagamento_por_concluir
from .pagamento_por_concluir import PagamentoPorConcluir

ROTA: Final = "/internal/list-orders"

#: O tecto da leitura (*proposta*), o mesmo da referencia de pagamento (`eventos/encomenda.py`).
TECTO_MS: Final = 2_000

#: Quantas se leem. shortcut: um contacto com mais de vinte encomendas por concluir numa loja so
#: ve as vinte mais recentes, e as outras pela referencia escrita. Revê-se quando a entrega fechar
#: as pagas (KAM-406), que e o que as acumula hoje.
LIMITE: Final = 20


class EncomendasPorLer(RuntimeError):
    """O COM nao deu uma resposta utilizavel. O motivo e curto e nao leva identificadores."""


@dataclass(frozen=True, slots=True)
class EncomendaAberta:
    order_id: str
    numero_publico: str
    estado: str
    #: Em centimos de AOA. `None` quando o COM nao o deu em digitos e em AOA: nao se diz.
    total_minor: int | None = None
    #: O prazo de pagamento ja passou (KAM-471). Nunca em numerario. Um COM anterior nao o diz.
    cobranca_vencida: bool = False
    #: KAM-403. Em que ponto esta o pagamento que ainda nao fechou, so com a flag dele.
    pagamento: PagamentoPorConcluir | None = None
    #: KAM-406. Em que ponto esta a preparacao, a parte do `estado`. `None` se nao comecou.
    preparacao: str | None = None
    #: KAM-399. Quem a cancela: `cliente`, `loja`, ou `pedido` se a loja ja o tem. `None` se nao se
    #: cancela por aqui, ou com a `COM_CANCELAMENTO` desligada.
    cancelamento: str | None = None
    #: KAM-408. Em que ponto esta a entrega, a parte do `estado`. `None` se ainda nao saiu.
    entrega: str | None = None
    #: KAM-411. A loja propos uma mudanca, e espera pela resposta do cliente.
    correccao: bool = False
    #: KAM-432. Ate quando a loja diz se aceita o pedido (ISO UTC). `None` se nao espera por ela.
    aprovacao_ate: str | None = None
    #: KAM-675. A loja deu-a por entregue, e o cliente ainda nao disse que a recebeu. So com a pergunta do COM ligada.
    por_confirmar: bool = False


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


def _encomenda(linha: Any, contact_id: str, *, incompletos: bool) -> EncomendaAberta:
    if not isinstance(linha, Mapping):
        raise EncomendasPorLer("linha_ilegivel")
    if str(linha.get("contactId") or "").lower() != contact_id.lower():
        raise EncomendasPorLer("linha_de_outro_contacto")
    campos = [linha.get(c) for c in ("orderId", "numeroPublico", "estado")]
    if not all(isinstance(c, str) and c for c in campos):
        raise EncomendasPorLer("linha_ilegivel")
    total = linha.get("totalMinor")
    em_digitos = isinstance(total, str) and total.isascii() and total.isdigit()
    preparacao = linha.get("preparacao")
    pagamento = pagamento_por_concluir.ler(linha.get("pagamento")) if incompletos else None
    # Uma recusa ou um silencio da loja dao mais um dia ao cliente: o prazo que conta e esse.
    ainda = pagamento is not None and pagamento.por_tentar(datetime.datetime.now(datetime.UTC))
    return EncomendaAberta(
        *campos,
        total_minor=int(total) if em_digitos and linha.get("currency") == "AOA" else None,
        cobranca_vencida=linha.get("cobrancaVencida") is True and not ainda,
        pagamento=pagamento,
        preparacao=preparacao if isinstance(preparacao, str) else None,
        cancelamento=c if (c := linha.get("cancelamento")) in ("cliente", "loja", "pedido") else None,
        entrega=e if isinstance(e := linha.get("entregaEstado"), str) else None,
        correccao=linha.get("correccaoProposta") is True,
        por_confirmar=linha.get("recepcaoPorConfirmar") is True,
        aprovacao_ate=a if isinstance(a := linha.get("aprovacaoAte"), str) and a else None,
    )


class EncomendasAbertas:
    """A porta pela API interna do COM, com o `ClienteDoCom` das tools de comercio."""

    __slots__ = ("_cliente", "_incompletos")

    def __init__(self, cliente: Any, *, incompletos: bool = False) -> None:
        self._cliente = cliente
        self._incompletos = incompletos

    def ler(
        self, *, tenant_id: str, contact_id: str, turn_id: str, com_concluidas: bool = False
    ) -> tuple[EncomendaAberta, ...]:
        """Da mais recente para a mais antiga. Sincrona: quem a chama do grafo usa uma *thread*.

        `com_concluidas` traz tambem as que ja fecharam (KAM-407).
        """
        filtro = {} if com_concluidas else {"nao_concluidas": True}
        try:
            pagina = self._cliente.chamar(
                ROTA,
                _Ctx(tenant_id, "vendedor", turn_id),
                {"contact_id": contact_id, **filtro, "limite": LIMITE},
                TECTO_MS,
            )
        except Exception as erro:  # noqa: BLE001 — o codigo do COM, a rede, um JSON partido
            raise EncomendasPorLer("com_indisponivel") from erro
        itens = pagina.get("itens")
        if not isinstance(itens, (list, tuple)):
            raise EncomendasPorLer("resposta_sem_itens")
        return tuple(_encomenda(linha, contact_id, incompletos=self._incompletos) for linha in itens)
