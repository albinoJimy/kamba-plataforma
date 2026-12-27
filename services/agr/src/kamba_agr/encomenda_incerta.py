"""A encomenda que se pediu ao COM e ficou sem resposta: existe ou nao? (KAM-440)

Duas portas numa classe, e nenhuma e uma tool: nenhum modelo as chama.

* `situacao` pergunta ao COM pelas partes da `intent_key` (o contacto, o `draft_id` e a
  `draft_version`), sem criar nada. A chave deriva-a so o COM, que e quem tem o segredo;
* `anotar` deixa a duvida escrita num `conversation.order_uncertain`. E ele que faz a pergunta
  repetir-se sem depender de o cliente escrever (`eventos/incertas.py`).

O id do turno nao vai no evento: e o da mensagem do WhatsApp, que leva o telefone dentro. Vai a
`tentativa_id`, que deriva dele.

shortcut: a guarda de telefone do `evt_emitir` recusa doze algarismos seguidos que comecem por 2449, e um
`draft_id` ou um `cart_id` em hexadecimal pode te-los (cerca de um em vinte mil). Recusado o evento, a
conversa passa logo a uma pessoa, como antes. Reve-se se a guarda passar a conhecer estes campos.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard
from kamba_core.id_estavel import id_estavel

ROTA: Final = "/internal/order-by-intent"
#: O tecto da pergunta (*proposta*), o das outras leituras do COM (`encomendas_abertas.py`).
TECTO_MS: Final = 2_000

CRIADA: Final = "criada"
A_DECORRER: Final = "a_decorrer"
INEXISTENTE: Final = "inexistente"
SITUACOES: Final = (CRIADA, A_DECORRER, INEXISTENTE)

#: Antes disto, um `inexistente` nao se diz a ninguem: o pedido que ficou sem resposta pode ainda vir a
#: caminho do COM. *Proposta*: mais do que os prazos das duas voltas do `criar_pedido` juntos.
IDADE_DEFINITIVA_S: Final = 30
#: Ate quando se volta a perguntar. Passado isto, responde uma pessoa. *Proposta*.
PRAZO_DA_DUVIDA_S: Final = 300

TIPO_DA_INCERTA: Final = "conversation.order_uncertain"
SQL_EMITIR_INCERTA: Final = (
    f"SELECT platform.evt_emitir('{TIPO_DA_INCERTA}', 1::smallint, %s::uuid, 'conversation', %s, "
    "jsonb_build_object('thread_id', %s::text, 'conversation_id', %s::text, 'contact_id', %s::text, "
    "'tentativa_id', %s::text, 'draft_id', %s::text, 'draft_version', %s::integer, 'cart_id', %s::text))"
)


class IncertaPorLer(RuntimeError):
    """O COM nao disse se a encomenda existe. O motivo e curto e nao leva identificadores."""


@dataclass(frozen=True, slots=True)
class Situacao:
    situacao: str
    #: Para o colega que atende, e nunca para o cliente.
    intent_key: str
    order_id: str | None = None
    numero_publico: str | None = None
    estado: str | None = None


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


def tentativa_id(turn_id: str) -> str:
    """Um UUID por confirmacao: o mesmo no turno que se repete, outro no toque seguinte."""
    return str(uuid.UUID(id_estavel("encomenda_incerta", turn_id)[:32]))


def _ler(corpo: Mapping[str, Any]) -> Situacao:
    situacao, chave = corpo.get("situacao"), corpo.get("intent_key")
    if situacao not in SITUACOES or not isinstance(chave, str) or not chave:
        raise IncertaPorLer("resposta_ilegivel")
    if situacao != CRIADA:
        return Situacao(situacao, chave)
    campos = [corpo.get(c) for c in ("order_id", "numero_publico", "estado")]
    if not all(isinstance(c, str) and c for c in campos):
        raise IncertaPorLer("encomenda_ilegivel")
    return Situacao(situacao, chave, *campos)


class EncomendasIncertas:
    """As duas portas. Sincronas: quem as chama do grafo ou da *event loop* usa uma *thread*."""

    __slots__ = ("_cliente", "_abrir", "_aviso")

    def __init__(
        self, cliente: Any, abrir_ligacao: Callable[[], Any], *, aviso: Callable[[str], None] | None = None
    ) -> None:
        self._cliente = cliente
        self._abrir = abrir_ligacao
        self._aviso = aviso

    def avisar(self, motivo: str) -> None:
        """Uma linha de registo, com um motivo de lista fechada."""
        if self._aviso is not None:
            self._aviso(motivo)

    def situacao(
        self, *, tenant_id: str, contact_id: str, draft_id: str, draft_version: int, turn_id: str
    ) -> Situacao:
        try:
            corpo = self._cliente.chamar(
                ROTA,
                _Ctx(tenant_id, "vendedor", turn_id),
                {"contact_id": contact_id, "draft_id": draft_id, "draft_version": draft_version},
                TECTO_MS,
            )
        except Exception as erro:  # noqa: BLE001 — a rede, um COM sem a rota, um JSON partido
            raise IncertaPorLer("com_indisponivel") from erro
        return _ler(corpo)

    def anotar(
        self,
        *,
        tenant_id: str,
        contact_id: str,
        conversation_id: str,
        turn_id: str,
        draft_id: str,
        draft_version: int,
        cart_id: str,
    ) -> None:
        """Emite o evento, numa transaccao so dele. Uma falha sobe: sem ele ninguem voltava a perguntar."""
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(
                    SQL_EMITIR_INCERTA,
                    (
                        tenant_id, conversation_id, f"{tenant_id}:{contact_id}", conversation_id, contact_id,
                        tentativa_id(turn_id), draft_id, draft_version, cart_id,
                    ),
                )
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — o evento ja ficou ou ja falhou
                pass
