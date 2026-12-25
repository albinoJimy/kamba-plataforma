"""O pagamento que nao fechou a primeira, do lado do cliente (KAM-403).

O COM diz em que ponto esta a ultima cobranca de uma encomenda (`platform.cobranca_situacao`), e
daqui saem o texto e os botoes, os mesmos no aviso que chega sozinho (`eventos/handlers.py`) e na
resposta a quem pergunta pelo pedido (`verticais/vendedor/encomendas.py`).

```text
recusado       a loja nao recebeu                «Tentar outra vez», «Outro meio», colega
parcial        a loja recebeu uma parte          «Pagar o que falta», colega
sem_resposta   a loja nao respondeu              «Já paguei», «Tentar outra vez», colega
```

As outras situacoes nao se tratam aqui: `em_processamento` e `em_verificacao` so tem uma frase, e o
`expirado` tem o aviso e o «Refazer pedido» do KAM-398.

**So existe com a `KAMBA_PAGAMENTOS_INCOMPLETOS` ligada**: sem ela, as duas leituras do COM
devolvem `None`, e nada muda na conversa.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .escolhas import Opcao
from .saida import (
    PREFIXO_DO_RESTO,
    PREFIXO_DE_OUTRO_MEIO,
    PREFIXO_DE_PAGO,
    PREFIXO_DE_TENTAR,
    titulo_do_botao,
)

RECUSADO: Final = "recusado"
SEM_RESPOSTA: Final = "sem_resposta"
PARCIAL: Final = "parcial"
EM_PROCESSAMENTO: Final = "em_processamento"
EM_VERIFICACAO: Final = "em_verificacao"
#: As que pedem ao cliente que faca alguma coisa. Sao tambem os `desfecho` do evento.
A_TENTAR: Final = (RECUSADO, SEM_RESPOSTA, PARCIAL)

BOTAO_DO_COLEGA: Final = "falar_com_humano"

# --------------------------------------------------------------- os textos
#
# *Proposta*, todos: o Armando aprova-os antes de a flag se ligar em producao.

TEXTOS_POR_CONCLUIR: Final = {
    "recusado": (
        "A loja diz que não recebeu o pagamento do pedido {numero_publico}.\n"
        "Se já pagou, confirme se o dinheiro saiu mesmo, e fale com um colega da loja. "
        "Se não, pode pagar até {prazo}, sem fazer outro pedido."
    ),
    "sem_resposta": (
        "A loja ainda não confirmou o pagamento do pedido {numero_publico}.\n"
        "Se já pagou, não pague outra vez: toque em «Já paguei», e peço de novo à loja que "
        "confirme. Se ainda não pagou, pode pagar até {prazo}."
    ),
    "parcial": (
        "A loja recebeu só uma parte do pagamento do pedido {numero_publico}.\n"
        "Valor recebido: {recebido}\n"
        "Valor em falta: {falta}\n"
        "Pode pagar o que falta até {prazo}."
    ),
}
#: No fim da recusa e do silencio, se a loja ja tinha confirmado uma parte antes.
TEXTO_DO_JA_RECEBIDO: Final = "\nA loja já tinha recebido {recebido}. Faltam {falta}."
#: Os mesmos, a quem pergunta pelo pedido: o numero sai no bloco de cima e os valores no de baixo,
#: e o bloco `text` do *renderer* nao leva algarismos.
TEXTOS_NA_CONSULTA: Final = {
    "recusado": (
        "A loja diz que não recebeu o pagamento deste pedido. Se já pagou, confirme se o dinheiro "
        "saiu mesmo, e fale com um colega da loja. Se não, pode tentar outra vez."
    ),
    "sem_resposta": (
        "A loja ainda não confirmou o pagamento deste pedido. Se já pagou, não pague outra vez: "
        "toque em «Já paguei», e peço de novo à loja que confirme."
    ),
    "parcial": "A loja recebeu só uma parte do pagamento deste pedido.",
}
#: R-165: quem pergunta antes de a loja confirmar. Sem o «ja paguei» ninguem avisou a loja, e
#: por isso pede-se: mandar esperar deixava o pedido expirar com o dinheiro pago. O numero do pedido sai no bloco de cima.
TEXTOS_EM_CURSO: Final = {
    # A guarda de saida recusa «pagamento» perto de «confirmado» sem o pagamento feito.
    "em_processamento": (
        "O pedido ainda está à espera do pagamento. Se já pagou, escreva «já paguei»: o pagamento "
        "fica em processamento, e aviso aqui quando houver resposta."
    ),
    "em_verificacao": (
        "O pagamento deste pedido está em processamento: a loja ainda o está a confirmar. Aviso "
        "aqui quando ela responder, e não precisa de pagar outra vez."
    ),
}
#: Na lista dos pedidos, no lugar do estado.
ROTULOS_POR_CONCLUIR: Final = {
    "recusado": "Pagamento não recebido",
    "sem_resposta": "Pagamento por confirmar",
    "parcial": "Falta pagar uma parte",
}
#: Depois do aviso de que o pedido expirou, se a loja ja tinha recebido uma parte.
TEXTO_DO_RECEBIDO_DO_EXPIRADO: Final = (
    "A loja já tinha recebido {recebido} deste pedido, e ficou registado que tem de lhe devolver "
    "esse valor."
)

#: O mesmo aviso, a quem nao se registou nada recebido: pode ter pago sem o dizer.
TEXTO_DE_QUEM_JA_PAGOU: Final = (
    "Se já pagou, escreva «já paguei» antes de fazer outro pedido."
)


@dataclass(frozen=True, slots=True)
class PagamentoPorConcluir:
    situacao: str
    recebido_minor: int
    falta_minor: int
    #: Ate quando se pode pagar, em ISO UTC.
    tentar_ate: str

    def por_tentar(self, agora: datetime.datetime) -> bool:
        """Se ha alguma coisa que o cliente ainda possa fazer por este pagamento."""
        return self.situacao in A_TENTAR and _instante(self.tentar_ate) > agora


def _instante(iso: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))


def _digitos(valor: Any) -> int | None:
    # O `bigint` do COM chega como cadeia (`semBigInt`).
    return int(valor) if isinstance(valor, str) and valor.isascii() and valor.isdigit() else None


def ler(corpo: Any) -> PagamentoPorConcluir | None:
    """O `pagamento` da resposta do COM, ou `None` se nao ha nada por concluir.

    Um que nao se perceba tambem e `None`: o cliente ouve a frase de sempre do pedido, que e
    verdadeira, em vez de um numero que ninguem conferiu.
    """
    if not isinstance(corpo, Mapping):
        return None
    recebido, falta = _digitos(corpo.get("recebidoMinor")), _digitos(corpo.get("faltaMinor"))
    situacao, ate = corpo.get("situacao"), corpo.get("tentarAte")
    if recebido is None or falta is None or not isinstance(situacao, str) or not isinstance(ate, str):
        return None
    try:
        if _instante(ate).tzinfo is None:
            return None
    except ValueError:
        return None
    return PagamentoPorConcluir(situacao, recebido, falta, ate)


def modelo_do_aviso(pagamento: PagamentoPorConcluir) -> str:
    """O texto do aviso, por preencher: com o que a loja ja recebeu, se recebeu alguma coisa."""
    modelo = TEXTOS_POR_CONCLUIR[pagamento.situacao]
    com_parte = pagamento.situacao != PARCIAL and pagamento.recebido_minor > 0
    return modelo + TEXTO_DO_JA_RECEBIDO if com_parte else modelo


def dinheiro_do_expirado(pagamento: PagamentoPorConcluir | None) -> str | None:
    """O que dizer do dinheiro de um pedido que expirou, ou `None` sem a flag."""
    from .validador.normalizacao import kz_display

    if pagamento is None:
        return None
    if pagamento.recebido_minor <= 0:
        return TEXTO_DE_QUEM_JA_PAGOU
    return TEXTO_DO_RECEBIDO_DO_EXPIRADO.format(recebido=kz_display(pagamento.recebido_minor))


def botoes(
    pagamento: PagamentoPorConcluir, numero_publico: str, *, outro_meio: bool
) -> tuple[str, ...]:
    """Os ids dos botoes da situacao, sem o do colega, que sai sempre no fim.

    `outro_meio`: se a loja tem mais algum activo para este pedido.
    """
    com_parte = pagamento.recebido_minor > 0
    ids = [f"{PREFIXO_DO_RESTO if com_parte else PREFIXO_DE_TENTAR}{numero_publico}"]
    if pagamento.situacao == SEM_RESPOSTA:
        ids.insert(0, f"{PREFIXO_DE_PAGO}{numero_publico}")
    # Com uma parte recebida o meio ja nao muda: o COM recusava-o.
    if outro_meio and pagamento.situacao == RECUSADO and not com_parte:
        ids.append(f"{PREFIXO_DE_OUTRO_MEIO}{numero_publico}")
    return tuple(ids)


def opcoes(
    pagamento: PagamentoPorConcluir, numero_publico: str, *, outro_meio: bool
) -> tuple[Opcao, ...]:
    """Os `botoes` e o colega, com os rotulos, para o aviso que sai sozinho."""
    ids = (*botoes(pagamento, numero_publico, outro_meio=outro_meio), BOTAO_DO_COLEGA)
    return tuple(Opcao(i, titulo_do_botao(i)) for i in ids)
