"""O que o cliente le de uma loja com o assistente parado por falta da mensalidade (KAM-605).

O assistente parado nao responde ao que o cliente escreve (KAM-534), e os avisos das encomendas ja feitas
continuam a sair. Um aviso que diga «escreva o nome de outro produto» convidava-o a falar para o vazio.

**Um so sitio, e no fim**: a mensagem compoe-se como sempre, e so ao gravar-se e que perde o que ja nao tem
resposta. Os botoes que ficam sao os que o CHR deixa passar (`BOTOES_COM_O_ASSISTENTE_PARADO`, em
`packages/core-ts/src/chr/chr.ts`), e um ensaio confronta as duas listas.

As mensagens-modelo da Meta nao se mudam aqui: o texto esta aprovado la fora, e os botoes delas passam todos.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from kamba_core import tenant_guard

from .contexto import PERSONA_DONO

#: As duas, como o `paragemLigada` do `core-ts`: sem a cobranca ligada ninguem retomava a loja.
VARIAVEIS_DA_PARAGEM: Final = ("KAMBA_MENSALIDADE", "KAMBA_PARAGEM_DO_ASSISTENTE")

#: O `SQL_ASSISTENTE_PARADO` do CHR. Uma loja sem assinatura nao esta parada.
SQL_ASSISTENTE_PARADO: Final = (
    "SELECT assistente_parado_em IS NOT NULL FROM platform.subscriptions WHERE tenant_id = %s"
)

#: Os botoes de uma encomenda ja feita. Os que comecam uma compra (`refazer:`, `confirm:`, o menu) ficam de fora.
BOTOES_QUE_PASSAM: Final = (
    "falta:", "dia:", "corr:", "enc:", "pagar:", "tentar:", "resto:", "pago:", "paguei:", "anexo:", "comprovativo:",
)
#: Leva a conversa a uma pessoa da loja, e nao ao assistente.
BOTAO_DO_COLEGA: Final = "falar_com_humano"
#: As perguntas que se respondem com um botao que fica.
_COM_RESPOSTA: Final = ("falta:", "dia:", "corr:", "anexo:", "pago:", "enc:")
#: Onde acabam as instrucoes da conta, no `texto_das_instrucoes`. O que vem antes escreveu-o a loja, e e como se paga:
#: «Escreva o numero do pedido na descricao» nao e um convite a escrever-nos.
_FIM_DAS_INSTRUCOES: Final = "\n\nValor a transferir: "
#: Manda-nos falar com uma pessoa: leva o botao, porque escrever nao chega la.
_COLEGA: Final = re.compile(r"\bcolega da loja\b")

#: O que muda de palavras, porque a frase leva mais do que o convite. *Proposta*, todas.
_TROCAS: Final = (
    (re.compile(r"escreva «já paguei»[^.?!\n]*"), "fale com um colega da loja"),
    (re.compile(r"peça aqui para falar com um colega"), "fale com um colega da loja"),
    (re.compile(r"Prefere falar com um colega( da loja)?\?"), "Se precisar, fale com um colega da loja."),
    (re.compile(r"Pode perguntar pelo seu pedido aqui, ou falar com um colega da loja\."),
     "Se precisar, fale com um colega da loja."),
)
#: Uma frase que so serve a quem tenha resposta.
_CONVITE: Final = re.compile(
    r"\b(toque(?! outra vez)|escreva|escrever|diga-me|diga-nos|(?<!sua )escolha|peça|peça-o|pergunte|pode perguntar|pode tentar"
    r"|podemos fazer|quer|quando quiser)\b",
    re.IGNORECASE,
)
_FRASE: Final = re.compile(r"[^.?!\n]+(?:[.?!](?![\s\n]|$)[^.?!\n]*)*[.?!]?[ \t]*")
_ENTRE_ASPAS: Final = re.compile(r"«([^»]+)»")


def paragem_ligada(ambiente: Mapping[str, str]) -> bool:
    return all(ambiente.get(v, "").strip() == "ligada" for v in VARIAVEIS_DA_PARAGEM)


def passa(identificador: str) -> bool:
    return identificador == BOTAO_DO_COLEGA or identificador.startswith(BOTOES_QUE_PASSAM)


def _id(opcao: str | Mapping[str, Any]) -> str:
    return opcao if isinstance(opcao, str) else str(opcao["id"])


def sem_convites(texto: str, ficam: Mapping[str, str]) -> str:
    """O mesmo texto sem as frases que pedem uma resposta que ninguem le.

    `ficam` sao os botoes que ficaram, `{id: titulo}`: «toque em «Já paguei»» continua a valer com o botao la.
    """
    instrucoes, fim, resto = texto.partition(_FIM_DAS_INSTRUCOES)
    if fim:
        return f"{instrucoes}{fim}{sem_convites(resto, ficam)}"
    for forma, troca in _TROCAS:
        texto = forma.sub(troca, texto)
    com_resposta = any(i.startswith(_COM_RESPOSTA) for i in ficam)

    def fica(frase: str) -> bool:
        # Um convite e sempre uma frase acabada: o nome de um artigo, numa linha so dele, nao se le como um.
        fim = frase.rstrip()[-1:]
        if fim not in (".", "?", "!") or set(_ENTRE_ASPAS.findall(frase)) & set(ficam.values()):
            return True
        return com_resposta if fim == "?" else _CONVITE.search(frase) is None

    linhas = []
    for linha in texto.split("\n"):
        # O nome de um artigo pode acabar em «?».
        nova = linha if linha.startswith("- ") else "".join(f for f in _FRASE.findall(linha) if fica(f)).rstrip()
        # Uma linha em branco separa; uma que ficou vazia desaparece.
        if nova or not linha.strip():
            linhas.append(nova)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip() or texto


def adaptar(
    ligacao: Any,
    estado: Mapping[str, Any],
    texto: str,
    botoes: Sequence[str | Mapping[str, Any]],
    lista: Sequence[Mapping[str, Any]],
    *,
    titulo_do_botao: Callable[[str], str],
) -> tuple[str, tuple[Any, ...], tuple[Any, ...]]:
    """`(texto, botoes, lista)` como saem. A loja le-se em cada mensagem, sem *cache*, numa transaccao so dela."""
    if estado.get("persona") == PERSONA_DONO:
        return texto, tuple(botoes), tuple(lista)
    with tenant_guard.tx(ligacao, estado["tenant_id"]) as cursor:
        cursor.execute(SQL_ASSISTENTE_PARADO, (estado["tenant_id"],))
        linha = cursor.fetchone()
    if linha is None or linha[0] is not True:
        return texto, tuple(botoes), tuple(lista)
    botoes, lista = (tuple(o for o in x if passa(_id(o))) for x in (botoes, lista))
    ficam = {_id(o): titulo_do_botao(o) if isinstance(o, str) else str(o["titulo"]) for o in (*botoes, *lista)}
    texto = sem_convites(texto, ficam)
    if _COLEGA.search(texto) and BOTAO_DO_COLEGA not in ficam and not lista and len(botoes) < 3:
        botoes = (*botoes, BOTAO_DO_COLEGA)
    return texto, botoes, lista


__all__ = [
    "BOTAO_DO_COLEGA",
    "BOTOES_QUE_PASSAM",
    "SQL_ASSISTENTE_PARADO",
    "VARIAVEIS_DA_PARAGEM",
    "adaptar",
    "paragem_ligada",
    "passa",
    "sem_convites",
]
