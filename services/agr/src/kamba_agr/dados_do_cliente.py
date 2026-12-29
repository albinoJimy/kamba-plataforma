"""Os dados que o cliente da de si (KAM-394): a porta para o COM, e o texto que nao se persiste.

A porta e das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama. **O COM nunca
devolve um valor**: diz que campos faltam, e se guardou. Quem le o nome e o NIF e o dono, no
painel.

## O que o cliente escreve nao entra no *checkpoint*

O LangGraph grava a entrada do turno antes do primeiro no, e a janela de mensagens volta ao
modelo nos turnos seguintes. Por isso quem tira a resposta da janela e o `turno.py`, antes do
`ainvoke`: no lugar dela fica a `MARCA_DOS_DADOS`, e o texto vai no `TEXTOS_POR_GUARDAR`, que so
vive o turno. A `platform.agent_messages` continua a ter a mensagem, como todas, com a retencao
dela.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Final

from kamba_core.direitos import (
    TIPO_ELIMINACAO,
    TIPO_EXPORTACAO,
    AuditoriaNaBase,
    PedidoEmCurso,
    PortaDeDireitos,
    RelogioDoSistema,
    com_tenant,
    pedir_apagamento,
)

EM_FALTA: Final = "/internal/customer-details"
GUARDAR: Final = "/internal/save-customer-detail"
APAGAR: Final = "/internal/delete-customer-details"

#: O tecto de cada chamada (*proposta*), o do carrinho guardado.
TECTO_MS: Final = 2_000

#: Os campos, pela ordem em que se perguntam. Os do COM (`services/com/src/clientes/contrato.ts`).
CAMPOS: Final = ("nome", "numero", "nif", "segundo_contacto", "email", "observacoes")

#: O que fica na janela no lugar do que o cliente escreveu. Sem algarismos, como as da guarda.
MARCA_DOS_DADOS: Final = "[dados do cliente]"

#: `message_id -> texto` das respostas deste turno. Posto pelo `turno.py`; os nos herdam-no.
TEXTOS_POR_GUARDAR: ContextVar[Mapping[str, str]] = ContextVar("textos_por_guardar", default={})


class DadosPorTratar(RuntimeError):
    """O COM ou a base nao deram uma resposta utilizavel. Sem valores nem identificadores."""


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


class DadosDoCliente:
    """A porta pela API interna do COM. Sincrona: quem a chama do grafo usa uma *thread*."""

    __slots__ = ("_abrir_ligacao", "_aviso", "_cliente", "com_copia")

    def __init__(
        self,
        cliente: Any,
        *,
        abrir_ligacao: Callable[[], Any],
        aviso: Callable[[str], None] | None = None,
        com_copia: bool = False,
    ) -> None:
        #: KAM-576. Se o cliente pode pedir a copia dos dados dele (`KAMBA_COPIA_DOS_DADOS`).
        self.com_copia = com_copia
        self._cliente = cliente
        self._abrir_ligacao = abrir_ligacao
        self._aviso = aviso

    def avisar(self, motivo: str) -> None:
        """O que aconteceu, para o registo do servico: so o nome do campo ou do desfecho."""
        if self._aviso is not None:
            self._aviso(motivo)

    def _chamar(self, rota: str, tenant_id: str, turn_id: str, corpo: dict[str, Any]) -> Any:
        try:
            return self._cliente.chamar(rota, _Ctx(tenant_id, "vendedor", turn_id), corpo, TECTO_MS)
        except Exception:  # noqa: BLE001 — o codigo do COM, a rede, um JSON partido
            self.avisar("erro")
            # `from None`: o corpo do pedido leva o que o cliente escreveu, e nao vai a um registo.
            raise DadosPorTratar(rota.rpartition("/")[2]) from None

    def falta(self, *, tenant_id: str, contact_id: str, turn_id: str) -> tuple[str, ...]:
        """Os campos que ainda se tem de perguntar, pela ordem."""
        valor = self._chamar(EM_FALTA, tenant_id, turn_id, {"contact_id": contact_id})
        lidos = valor.get("falta") if isinstance(valor, Mapping) else None
        if not isinstance(lidos, list) or any(c not in CAMPOS for c in lidos):
            self.avisar("erro")
            raise DadosPorTratar("campos_ilegiveis")
        return tuple(lidos)

    def guardar(
        self,
        *,
        tenant_id: str,
        contact_id: str,
        turn_id: str,
        campo: str,
        resposta: str,
        valor: str | None = None,
    ) -> bool:
        """`False` se o valor nao serve para o campo. O COM e que o valida."""
        corpo = {"contact_id": contact_id, "campo": campo, "resposta": resposta}
        if valor is not None:
            corpo["valor"] = valor
        return self._chamar(GUARDAR, tenant_id, turn_id, corpo).get("guardado") is True

    def largar_observacoes(self, *, tenant_id: str, contact_id: str, turn_id: str) -> None:
        """As observacoes de um pedido que nao chegou a nascer."""
        self._chamar(APAGAR, tenant_id, turn_id, {"contact_id": contact_id, "so_observacoes": True})

    def apagar(self, *, tenant_id: str, contact_id: str, turn_id: str) -> None:
        """Regista o pedido de eliminacao do titular. **Nao apaga nada** (KAM-576).

        Apaga o `onboarding-lote`, pelo pedido: e ele que ve a retencao legal e a encomenda por
        entregar, e que espera que a conversa pare, para esta resposta chegar a quem a pediu. O
        `turn_id` fica na assinatura, que e a das outras operacoes.
        """

        def registar(cursor: Any) -> None:
            porta = PortaDeDireitos(relogio=RelogioDoSistema(), auditoria=AuditoriaNaBase(cursor))
            pedido = porta.receber(
                cursor, tenant_id=tenant_id, requerente=contact_id, tipo=TIPO_ELIMINACAO
            )
            pedir_apagamento(cursor, pedido)

        try:
            com_tenant(self._abrir_ligacao, tenant_id, registar)
        except PedidoEmCurso:
            pass  # ja o tinha pedido
        except Exception:  # noqa: BLE001 — a base em baixo; nada se diz por feito
            self.avisar("erro")
            raise DadosPorTratar("pedido_de_eliminacao") from None

    def copiar(self, *, tenant_id: str, contact_id: str, turn_id: str) -> None:
        """Regista o pedido da copia (KAM-576). O endereco da-o o envio, e a copia escreve-se quando se abre."""

        def registar(cursor: Any) -> None:
            porta = PortaDeDireitos(relogio=RelogioDoSistema(), auditoria=AuditoriaNaBase(cursor))
            porta.receber(cursor, tenant_id=tenant_id, requerente=contact_id, tipo=TIPO_EXPORTACAO)

        try:
            com_tenant(self._abrir_ligacao, tenant_id, registar)
        except PedidoEmCurso:
            pass  # a mensagem de antes nao saiu: esta leva o endereco desse pedido
        except Exception:  # noqa: BLE001 — a base em baixo; nada se promete
            self.avisar("erro")
            raise DadosPorTratar("pedido_da_copia") from None


__all__ = [
    "CAMPOS",
    "MARCA_DOS_DADOS",
    "TEXTOS_POR_GUARDAR",
    "DadosDoCliente",
    "DadosPorTratar",
]
