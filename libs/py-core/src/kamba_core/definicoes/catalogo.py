"""O catalogo das definicoes da loja (KAM-425).

A fonte e `policy/definicoes_da_loja.yaml`; isto e a copia dos leitores em Python.
O `tests/test_definicoes_da_loja.py` recusa-a se divergir, como recusa a de
TypeScript (`packages/core-ts/src/definicoes/catalogo.ts`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: A versao do catalogo, a do ficheiro da politica.
VERSAO: Final = "1.5.0"

#: O valor de uma definicao: sim ou nao, um inteiro, ou o codigo de uma opcao.
Valor = bool | int | str


@dataclass(frozen=True)
class Booleano:
    chave: str
    omissao: bool

    def aceita(self, valor: object) -> bool:
        return isinstance(valor, bool)


@dataclass(frozen=True)
class Inteiro:
    chave: str
    unidade: str
    omissao: int
    minimo: int
    maximo: int

    def aceita(self, valor: object) -> bool:
        # `True` e um `int` em Python, e aqui nao e um inteiro.
        return isinstance(valor, int) and not isinstance(valor, bool) and self.minimo <= valor <= self.maximo


@dataclass(frozen=True)
class Escolha:
    chave: str
    omissao: str
    opcoes: tuple[str, ...]

    def aceita(self, valor: object) -> bool:
        return isinstance(valor, str) and valor in self.opcoes


Definicao = Booleano | Inteiro | Escolha

#: Os minutos sem o dono escrever que devolvem a conversa ao Assistente.
SILENCIO_DO_DONO: Final = Inteiro(
    chave="atendimento.silencio_dono_min", unidade="minutos", omissao=30, minimo=5, maximo=240
)

#: Os dias que a loja da a si propria para resolver uma devolucao (KAM-404).
PRAZO_DA_DEVOLUCAO: Final = Inteiro(
    chave="pagamentos.prazo_devolucao_dias", unidade="dias", omissao=3, minimo=1, maximo=30
)

#: Se a loja lembra as marcacoes ao cliente (KAM-438).
LEMBRAR_MARCACOES: Final = Booleano(chave="lembretes.marcacao", omissao=True)

#: Quantas horas antes da marcacao sai o lembrete (KAM-438).
ANTECEDENCIA_DO_LEMBRETE: Final = Inteiro(
    chave="lembretes.marcacao_antecedencia_h", unidade="horas", omissao=24, minimo=2, maximo=72
)

#: Os meios por onde a loja recebe (KAM-400). Le-os o COM; aqui estao para a copia bater certo.
PAGAMENTO_TRANSFERENCIA: Final = Booleano(chave="pagamento.transferencia", omissao=True)
PAGAMENTO_MULTICAIXA_EXPRESS: Final = Booleano(chave="pagamento.multicaixa_express", omissao=True)
PAGAMENTO_NUMERARIO_LOJA: Final = Booleano(chave="pagamento.numerario_loja", omissao=False)
PAGAMENTO_NUMERARIO_ENTREGA: Final = Booleano(chave="pagamento.numerario_entrega", omissao=False)

#: Quantos dias se guarda o carrinho que o cliente deixou a meio (KAM-393).
CARRINHO_GUARDAR_DIAS: Final = Inteiro(
    chave="carrinho.guardar_dias", unidade="dias", omissao=7, minimo=1, maximo=30
)

#: Se a loja lembra ao cliente o carrinho que ele deixou (KAM-393).
CARRINHO_LEMBRAR: Final = Booleano(chave="carrinho.lembrar", omissao=True)

#: Quantos minutos sem o cliente escrever ate ao lembrete do carrinho (KAM-393).
CARRINHO_LEMBRAR_APOS: Final = Inteiro(
    chave="carrinho.lembrar_apos_min", unidade="minutos", omissao=120, minimo=60, maximo=720
)

#: Se a loja sugere produtos a quem junta um artigo ao carrinho (KAM-413). Le-a o `search_catalog`.
CARRINHO_SUGERIR: Final = Booleano(chave="carrinho.sugerir", omissao=True)

#: O que a loja quer saber do cliente antes da encomenda (KAM-394). Le-os o COM.
CLIENTE_SEGUNDO_CONTACTO: Final = Booleano(chave="cliente.pedir_segundo_contacto", omissao=False)
CLIENTE_EMAIL: Final = Booleano(chave="cliente.pedir_email", omissao=False)
CLIENTE_OBSERVACOES: Final = Booleano(chave="cliente.pedir_observacoes", omissao=False)
CLIENTE_NIF: Final = Booleano(chave="cliente.exigir_nif", omissao=False)

#: Quanto tempo a loja guarda o stock a espera do pagamento, por meio (KAM-398). Os limites
#: sao a decisao 9(a) do fundador: 30 minutos a 72 horas.
PRAZO_TRANSFERENCIA: Final = Inteiro(
    chave="reserva.prazo_transferencia_min", unidade="minutos", omissao=1440, minimo=30, maximo=4320
)
PRAZO_MULTICAIXA_EXPRESS: Final = Inteiro(
    chave="reserva.prazo_multicaixa_express_min", unidade="minutos", omissao=1440, minimo=30, maximo=4320
)
PRAZO_NUMERARIO_LOJA: Final = Inteiro(
    chave="reserva.prazo_numerario_loja_min", unidade="minutos", omissao=1440, minimo=30, maximo=4320
)
PRAZO_NUMERARIO_ENTREGA: Final = Inteiro(
    chave="reserva.prazo_numerario_entrega_min", unidade="minutos", omissao=1440, minimo=30, maximo=4320
)

#: Se a loja confere a encomenda antes de a dar por pronta (KAM-406). Estas quatro le-as o COM.
ENCOMENDAS_CONFERENCIA: Final = Booleano(chave="encomendas.conferencia", omissao=True)

#: Quantas horas a loja da a si propria para ter uma encomenda pronta (KAM-406).
ENCOMENDAS_PRAZO: Final = Inteiro(
    chave="encomendas.preparacao_prazo_h", unidade="horas", omissao=24, minimo=1, maximo=168
)

#: O que se oferece ao cliente quando falta um artigo, alem de um colega (KAM-406).
ENCOMENDAS_FALTA_SEGUIR: Final = Booleano(chave="encomendas.falta_seguir", omissao=False)
ENCOMENDAS_FALTA_REEMBOLSO: Final = Booleano(chave="encomendas.falta_reembolso", omissao=False)

#: Se o cliente cancela sozinho uma encomenda ja paga ate ela estar em preparacao (KAM-399).
ENCOMENDAS_CANCELAR_PAGA: Final = Booleano(chave="encomendas.cancelar_paga", omissao=False)

#: Se a loja aceita cada encomenda antes de o cliente a pagar, e quanto tempo tem (KAM-432). Le-as o COM.
ENCOMENDAS_APROVAR: Final = Booleano(chave="encomendas.aprovar", omissao=False)
ENCOMENDAS_APROVACAO_PRAZO: Final = Inteiro(
    chave="encomendas.aprovacao_prazo_min", unidade="minutos", omissao=720, minimo=15, maximo=1380
)

#: Quantas horas a loja da a si propria para entregar uma encomenda que saiu, e as partes do dia em
#: que volta a tentar uma que falhou (KAM-408). Le-as o COM.
ENTREGAS_PRAZO: Final = Inteiro(
    chave="entregas.transito_prazo_h", unidade="horas", omissao=6, minimo=1, maximo=72
)
ENTREGAS_MANHA: Final = Booleano(chave="entregas.periodo_manha", omissao=False)
ENTREGAS_TARDE: Final = Booleano(chave="entregas.periodo_tarde", omissao=False)
ENTREGAS_NOITE: Final = Booleano(chave="entregas.periodo_noite", omissao=False)

#: Todas, pela ordem da politica.
CATALOGO: Final[tuple[Definicao, ...]] = (
    SILENCIO_DO_DONO,
    PRAZO_DA_DEVOLUCAO,
    LEMBRAR_MARCACOES,
    ANTECEDENCIA_DO_LEMBRETE,
    PAGAMENTO_TRANSFERENCIA,
    PAGAMENTO_MULTICAIXA_EXPRESS,
    PAGAMENTO_NUMERARIO_LOJA,
    PAGAMENTO_NUMERARIO_ENTREGA,
    CARRINHO_GUARDAR_DIAS,
    CARRINHO_LEMBRAR,
    CARRINHO_LEMBRAR_APOS,
    CARRINHO_SUGERIR,
    CLIENTE_SEGUNDO_CONTACTO,
    CLIENTE_EMAIL,
    CLIENTE_OBSERVACOES,
    CLIENTE_NIF,
    PRAZO_TRANSFERENCIA,
    PRAZO_MULTICAIXA_EXPRESS,
    PRAZO_NUMERARIO_LOJA,
    PRAZO_NUMERARIO_ENTREGA,
    ENCOMENDAS_CONFERENCIA,
    ENCOMENDAS_PRAZO,
    ENCOMENDAS_FALTA_SEGUIR,
    ENCOMENDAS_FALTA_REEMBOLSO,
    ENCOMENDAS_CANCELAR_PAGA,
    ENCOMENDAS_APROVAR,
    ENCOMENDAS_APROVACAO_PRAZO,
    ENTREGAS_PRAZO,
    ENTREGAS_MANHA,
    ENTREGAS_TARDE,
    ENTREGAS_NOITE,
)
