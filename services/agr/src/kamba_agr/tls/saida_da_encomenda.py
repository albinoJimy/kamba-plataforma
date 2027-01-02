"""A saida da encomenda, dita ao cliente (KAM-408).

O COM diz em que ponto esta a entrega, a parte do pagamento: uma encomenda em numerario sai por
pagar. Daqui saem os avisos do `order.delivery_changed` (a caminho, entregue, nao foi possivel), a
escolha do novo dia depois de uma falha, e o que a consulta da encomenda mostra.

**Quem decide se ha dias a oferecer e o COM.** Sem opcoes, a conversa passa a um colega.

As linhas com algarismos (o dia combinado) sao *facts* `store_line`, como as da preparacao.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..escolhas import Opcao, diz_uma_posicao
from ..saida import PREFIXO_DO_NAO_RECEBI, PREFIXO_DO_NOVO_DIA, PREFIXO_DO_RECEBI, TITULO_DO_PERIODO, dia_do_id, titulo_do_botao
from .erros import Fact
from .levantamento import DIAS, MESES, factos_das_linhas
from .preparacao import COLEGA, TextoRecusado

TIPO_DA_ENTREGA: Final = "order.delivery_changed"

EM_TRANSITO: Final = "em_transito"
FALHADA: Final = "falhada"
ENTREGUE: Final = "entregue"
ESTADOS: Final = (EM_TRANSITO, FALHADA, ENTREGUE)

#: Os motivos que o cliente ouve. O `outro` so a loja o sabe.
MORADA: Final = "morada_nao_encontrada"
RECUSOU: Final = "cliente_recusou"
AUSENTE: Final = "cliente_ausente"

#: O motivo da passagem a um colega.
MOTIVO_DA_PASSAGEM: Final = "entrega_falhada"
#: O nome da saida na lista dos dias (criterio do ticket): vai para um colega.
TITULO_DE_OUTRA_ALTURA: Final = "Outra altura"

#: *Proposta* ao fundador (KAM-408).
TEXTOS_DA_ENTREGA_FEITA: Final = {
    "a_caminho": "O seu pedido está a caminho.",
    "paga_ao_receber": "O pagamento faz-se em numerário, quando o receber.",
    "entregue": (
        "O seu pedido foi entregue. Se alguma coisa não estiver certa, fale com um colega da loja."
    ),
    "levantado": (
        "O seu pedido foi levantado na loja. Se alguma coisa não estiver certa, fale com um colega "
        "da loja."
    ),
    # KAM-675. Com a pergunta ligada, no lugar dos dois de cima.
    "diz_entregue": "A loja marcou o seu pedido como entregue.",
    "diz_levantado": "A loja marcou o seu pedido como levantado.",
    "recebeu": "Recebeu o seu pedido?",
    "recebi": (
        "Obrigado por confirmar. Ficou registado que recebeu o seu pedido. Se alguma coisa não "
        "estiver certa, fale com um colega da loja."
    ),
    "nao_recebi": (
        "Ficou registado que não recebeu o seu pedido. Vou passar a conversa a um colega da loja. "
        "Ele responde-lhe aqui."
    ),
    # Com o atendimento em baixo. O botao e o «Não recebi» outra vez: volta a tentar com o mesmo motivo.
    "nao_recebi_sem_colega": (
        "Ficou registado que não recebeu o seu pedido. Não consegui passar a conversa a um colega da loja "
        "agora. Toque outra vez em «Não recebi» daqui a pouco."
    ),
    "nao_recebi_por_registar": (
        "Vou passar a conversa a um colega da loja, para ver o que aconteceu ao seu pedido. Ele "
        "responde-lhe aqui."
    ),
    "por_entregar": (
        "A loja ainda não marcou este pedido como entregue. Prefere falar com um colega da loja?"
    ),
    "falhou": "A loja não conseguiu entregar o seu pedido.",
    AUSENTE: "A loja foi entregar o seu pedido e não encontrou ninguém.",
    MORADA: "A loja foi entregar o seu pedido e não encontrou a morada.",
    RECUSOU: "A loja foi entregar o seu pedido e a entrega não foi aceite.",
    "que_dia": "Quando quer que a loja volte a tentar?",
    "passa_ao_colega": "Vou passar a conversa a um colega da loja, que combina consigo o que fazer.",
    "fale_com_o_colega": "Para combinar o que fazer, fale com um colega da loja.",
    "combinado": "Fica combinado. A loja volta a tentar a entrega neste dia:",
    "ja_combinado": "Já tinha escolhido outro dia, e é esse que vale:",
    "por_entregar_outra_vez": "A loja volta a tentar a entrega neste dia:",
    "para_mudar": "Para o mudar, fale com um colega da loja.",
    "dia_indisponivel": (
        "Esse dia já não está disponível para a entrega. Prefere falar com um colega da loja?"
    ),
    "ja_nao_se_muda": (
        "Já não consigo mudar o dia desta entrega por aqui. Prefere falar com um colega da loja?"
    ),
    "falta_confirmar": "Falta a loja confirmar o pagamento.",
}


@dataclass(frozen=True, slots=True)
class NovoDia:
    #: `AAAA-MM-DD`, na data de Luanda.
    dia: str
    periodo: str

    @property
    def por_extenso(self) -> str:
        data = datetime.date.fromisoformat(self.dia)
        semana = DIAS[data.weekday()]
        nome = semana if data.weekday() > 4 else f"{semana}-feira"
        return f"{nome[0].upper()}{nome[1:]}, {data.day} de {MESES[data.month - 1]}, {TITULO_DO_PERIODO[self.periodo]}"


@dataclass(frozen=True, slots=True)
class LeituraDaEntrega:
    estado: str
    version: int
    entrega_modo: str
    motivo: str | None = None
    #: O dia que o cliente ja escolheu depois da ultima falha.
    escolha: NovoDia | None = None
    opcoes: tuple[NovoDia, ...] = ()
    #: KAM-675. Pergunta-se se recebeu: esta entregue, o COM tem a pergunta ligada, e ele ainda nao disse que sim.
    por_confirmar: bool = False


def _novo_dia(corpo: Any) -> NovoDia | None:
    if not isinstance(corpo, Mapping) or corpo.get("periodo") not in TITULO_DO_PERIODO:
        return None
    try:
        dia = datetime.date.fromisoformat(str(corpo.get("dia")))
    except ValueError:
        return None
    return NovoDia(dia.isoformat(), corpo["periodo"])


def ler_entrega(corpo: Any) -> LeituraDaEntrega | None:
    """O campo `saida` da leitura. `None` sem ele, ou numa forma que nao se conhece.

    Como na preparacao, um campo que nao se percebe nao parte a leitura: ela serve para cobrar.
    """
    if not isinstance(corpo, Mapping) or corpo.get("estado") not in ESTADOS:
        return None
    version = corpo.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        return None
    motivo = corpo.get("motivo")
    opcoes = tuple(_novo_dia(o) for o in corpo.get("opcoes") or ())
    return LeituraDaEntrega(
        estado=corpo["estado"],
        version=version,
        entrega_modo=str(corpo.get("entregaModo") or ""),
        motivo=motivo if isinstance(motivo, str) else None,
        escolha=_novo_dia(corpo.get("escolha")),
        opcoes=tuple(o for o in opcoes if o is not None),
        por_confirmar=corpo["estado"] == ENTREGUE and corpo.get("recebeu", True) is not True,
    )


def _com_facts(
    numero_publico: str, lido_em: str, partes: Iterable[str], da_loja: tuple[str, ...], total: int | None = None
) -> str:
    """O texto, conferido pela camada 2 contra o pedido, o valor e as linhas. Levanta se nao bater."""
    from ..validador.veredicto import validar

    contador = iter(range(len(da_loja)))
    facts = (
        Fact("pedido", "order_number", numero_publico, lido_em),
        *(() if total is None else (Fact("pedido", "total", total, lido_em),)),
        *factos_das_linhas(da_loja, lambda: f"linha-{next(contador)}", lido_em),
    )
    texto = "\n".join(partes)
    if not validar(texto, facts).ok:
        raise TextoRecusado("numero_sem_fact")
    return texto


def frase_da_falha(motivo: str | None) -> str:
    return TEXTOS_DA_ENTREGA_FEITA[motivo if motivo in (AUSENTE, MORADA, RECUSOU) else "falhou"]


def opcoes_do_novo_dia(numero_publico: str, opcoes: Iterable[NovoDia]) -> tuple[Opcao, ...]:
    """Os dias que o COM deu, mais a «Outra altura», que e o colega."""
    ids = [f"{PREFIXO_DO_NOVO_DIA}{numero_publico}:{o.dia}:{o.periodo}" for o in opcoes]
    return (*(Opcao(i, titulo_do_botao(i)) for i in ids), Opcao(COLEGA, TITULO_DE_OUTRA_ALTURA))


def opcoes_do_recebeu(numero_publico: str) -> tuple[Opcao, ...]:
    """«Sim, recebi», «Não recebi» e o colega (KAM-675)."""
    ids = (f"{PREFIXO_DO_RECEBI}{numero_publico}", f"{PREFIXO_DO_NAO_RECEBI}{numero_publico}", COLEGA)
    return tuple(Opcao(i, titulo_do_botao(i)) for i in ids)


def nota_do_dinheiro(encomenda: Any) -> tuple[tuple[str, ...], int | None]:
    """Sai por pagar: as linhas do numerario, e o valor a ter pronto."""
    from ..validador.normalizacao import kz_display

    if encomenda.estado != "aguarda_pagamento" or encomenda.meio_pagamento != "numerario_entrega":
        return (), None
    frase = TEXTOS_DA_ENTREGA_FEITA["paga_ao_receber"]
    cobranca = encomenda.cobranca
    if cobranca is None or not encomenda.cobranca_do_meio:
        return (frase,), None
    return (frase, f"Valor a pagar: {kz_display(cobranca.valor_minor)}"), cobranca.valor_minor


@dataclass(frozen=True, slots=True)
class AvisoDaEntrega:
    texto: str
    opcoes: tuple[Opcao, ...] = ()
    #: Nao ha dia a oferecer: a conversa passa a um colega, e e o HND que manda o texto.
    passa: bool = False


def aviso_da_entrega(encomenda: Any, version: Any) -> AvisoDaEntrega | None:
    """O aviso de um passo da entrega, ou `None` se ja nao vale.

    **A versao decide**: a loja pode ter registado outro passo entre o evento e agora, e esse traz
    o aviso dele. Um cliente que ja escolheu o dia tambem mudou a versao.
    """
    lida: LeituraDaEntrega | None = encomenda.saida
    if lida is None or lida.version != version or not encomenda.numero_publico:
        return None
    pedido = f"Pedido: {encomenda.numero_publico}"
    dizer = TEXTOS_DA_ENTREGA_FEITA

    def escrever(partes: Iterable[str], total: int | None = None) -> str:
        return _com_facts(encomenda.numero_publico, encomenda.lido_em, partes, (), total)

    if lida.estado == EM_TRANSITO:
        linhas, total = nota_do_dinheiro(encomenda)
        return AvisoDaEntrega(escrever((dizer["a_caminho"], pedido, *linhas), total))
    if lida.estado == ENTREGUE and lida.por_confirmar:
        frase = dizer["diz_levantado" if lida.entrega_modo == "levantamento" else "diz_entregue"]
        return AvisoDaEntrega(escrever((frase, pedido, "", dizer["recebeu"])), opcoes_do_recebeu(encomenda.numero_publico))
    if lida.estado == ENTREGUE:
        frase = dizer["levantado" if lida.entrega_modo == "levantamento" else "entregue"]
        return AvisoDaEntrega(escrever((frase, pedido)), (Opcao(COLEGA, titulo_do_botao(COLEGA)),))
    if lida.escolha is not None:
        return None
    falha = frase_da_falha(lida.motivo)
    if not lida.opcoes:
        return AvisoDaEntrega(escrever((falha, pedido, "", dizer["passa_ao_colega"])), passa=True)
    return AvisoDaEntrega(
        escrever((falha, pedido, "", dizer["que_dia"])),
        opcoes_do_novo_dia(encomenda.numero_publico, lida.opcoes),
    )


def linha_do_dia(novo: NovoDia) -> str:
    return f"Nova entrega: {novo.por_extenso}"


@dataclass(frozen=True, slots=True)
class RespostaDoNovoDia:
    """O que o COM respondeu a escolha. `motivo` a `None`: ficou combinado."""

    numero_publico: str
    motivo: str | None
    escolha: NovoDia | None = None


def ler_resposta_do_dia(corpo: Mapping[str, Any]) -> RespostaDoNovoDia | None:
    """`None` numa resposta que nao diz o que aconteceu: nunca se diz «combinado» sem o dia."""
    numero, motivo = corpo.get("numeroPublico"), corpo.get("motivo")
    escolha = _novo_dia(corpo.get("escolha"))
    feito = corpo.get("feito") is True
    if not isinstance(numero, str) or (escolha is None if feito else not isinstance(motivo, str)):
        return None
    return RespostaDoNovoDia(numero, None if feito else motivo, escolha)


def texto_do_novo_dia(resposta: RespostaDoNovoDia, lido_em: str) -> str:
    dizer = TEXTOS_DA_ENTREGA_FEITA
    pedido = f"Pedido: {resposta.numero_publico}"
    if resposta.escolha is not None and resposta.motivo in (None, "ja_reagendada"):
        linha = linha_do_dia(resposta.escolha)
        abre = dizer["combinado" if resposta.motivo is None else "ja_combinado"]
        partes = (abre, linha, pedido, dizer["para_mudar"])
        return _com_facts(resposta.numero_publico, lido_em, partes, (linha,))
    # Uma pergunta fica no fim, para o «sim» ser a resposta a ela.
    recusa = "dia_indisponivel" if resposta.motivo == "periodo_indisponivel" else "ja_nao_se_muda"
    return _com_facts(resposta.numero_publico, lido_em, (pedido, dizer[recusa]), ())


#: Quem responde so com um dia nao escreve mais do que isto.
_MAIOR_RESPOSTA: Final = 80
#: Por escrito, **so** um dia ou uma parte do dia, e o que se poe a volta. «boa tarde» nao e.
_DIZ_UM_DIA: Final = re.compile(
    r"(?:(?:ola|ok|sim|entao|eu|pode|podem|ser|quero|queria|prefiro|escolho|vir|entregar|"
    r"na|no|a|o|as|ao|de|da|do|pela|pelo|dia|proxima|proximo|depois|feira|mais|por favor|pf|e|"
    r"se faz favor|obrigad[oa]) )*"
    r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo|seg|ter|qua|qui|sex|sab|dom|amanha|manha|tarde|noite|dia \d{1,2}|"
    r"\d{1,2} de [a-z]+|\d{1,2} \d{1,2})"
    r"(?: (?:feira|de|da|a|na|no|pela|amanha|manha|tarde|noite|por favor|pf|\d{1,2}|"
    r"se faz favor|obrigad[oa]))*"
)


def escreveu_um_dia(ids: Iterable[str], frase: str) -> bool:
    """Se respondeu por escrito a pergunta do novo dia. Mostra-se outra vez: so o toque escolhe."""
    return any(i.startswith(PREFIXO_DO_NOVO_DIA) for i in ids) and (
        diz_uma_posicao(frase) or len(frase) <= _MAIOR_RESPOSTA and _DIZ_UM_DIA.fullmatch(frase) is not None
    )


_A_VOLTA: Final = r"ola|ok|eu|entao|bom dia|boa tarde|boa noite"
_O_PEDIDO: Final = r"(?:o|a|o meu|a minha) (?:pedido|encomenda|compra)"
#: Por escrito, **so** a resposta. «recebi mas veio partido» nao e um sim: segue a conversa.
_DIZ_QUE_RECEBEU: Final = re.compile(
    rf"(?:(?:{_A_VOLTA}|sim|ja) )*(?:sim|ja|recebi|chegou|levantei)"
    rf"(?: (?:sim|ja|tudo|bem|certo|hoje|ontem|{_O_PEDIDO}|por favor|obrigad[oa]))*"
)
_DIZ_QUE_NAO: Final = re.compile(rf"(?:(?:{_A_VOLTA}|ainda) )*nao(?: (?:ainda|nada|ate agora|hoje))*")
#: Com o verbo, entende-se tambem sem a pergunta a vista: «ainda não recebi a encomenda», «o pedido nunca chegou».
_DIZ_QUE_NAO_RECEBEU: Final = re.compile(
    rf"(?:(?:{_A_VOLTA}|ainda|afinal|mas|nao|{_O_PEDIDO}) )*(?:nao|nunca) (?:(?:me|a|o|ainda) )*"
    r"(?:recebi|chegou|levantei|entregaram|foi entregue|foi levantad[oa]|veio|apareceu)"
    rf"(?: (?:ainda|nada|ate agora|ate hoje|hoje|aqui|nenhum|nenhuma|pedido|encomenda|compra|por favor|{_O_PEDIDO}))*"
)


def respondeu_se_recebeu(ids: Iterable[str], frase: str) -> str | None:
    """O id que a resposta escrita ao «Recebeu o seu pedido?» escolhe, ou `None` (KAM-675)."""
    if len(frase) > _MAIOR_RESPOSTA:
        return None
    if _DIZ_QUE_RECEBEU.fullmatch(frase):
        prefixo = PREFIXO_DO_RECEBI
    elif _DIZ_QUE_NAO.fullmatch(frase) or diz_que_nao_recebeu(frase):
        prefixo = PREFIXO_DO_NAO_RECEBI
    else:
        return None
    return next((i for i in ids if i.startswith(prefixo)), None)


def diz_que_nao_recebeu(frase: str) -> bool:
    """Numa `frase_limpa`, se diz **so** que a encomenda nao chegou. «não recebi o troco» nao e isso."""
    return len(frase) <= _MAIOR_RESPOSTA and _DIZ_QUE_NAO_RECEBEU.fullmatch(frase) is not None


def texto_do_recebi(numero_publico: str, feito: bool, lido_em: str) -> str:
    """O que se responde ao «Sim, recebi». Uma entrega que a loja corrigiu entretanto nao se confirma."""
    pedido, dizer = f"Pedido: {numero_publico}", TEXTOS_DA_ENTREGA_FEITA
    # Uma pergunta fica no fim, para o «sim» ser a resposta a ela.
    partes = (dizer["recebi"], pedido) if feito else (pedido, dizer["por_entregar"])
    return _com_facts(numero_publico, lido_em, partes, ())


def novo_dia_do_toque(valor: str) -> tuple[str, str, str]:
    """`(numero publico, dia, periodo)` do que vem a seguir ao prefixo. A forma ja foi validada."""
    lido = dia_do_id(f"{PREFIXO_DO_NOVO_DIA}{valor}")
    if lido is None:
        raise ValueError("id de novo dia fora da forma")
    return lido


__all__ = [
    "AvisoDaEntrega",
    "EM_TRANSITO",
    "ENTREGUE",
    "FALHADA",
    "LeituraDaEntrega",
    "MOTIVO_DA_PASSAGEM",
    "NovoDia",
    "RespostaDoNovoDia",
    "TEXTOS_DA_ENTREGA_FEITA",
    "TIPO_DA_ENTREGA",
    "aviso_da_entrega",
    "diz_que_nao_recebeu",
    "escreveu_um_dia",
    "frase_da_falha",
    "ler_entrega",
    "ler_resposta_do_dia",
    "linha_do_dia",
    "nota_do_dinheiro",
    "novo_dia_do_toque",
    "opcoes_do_novo_dia",
    "opcoes_do_recebeu",
    "respondeu_se_recebeu",
    "texto_do_novo_dia",
    "texto_do_recebi",
]
