"""O nome, o numero e os outros dados do cliente, pedidos antes da encomenda (KAM-394).

So com `KAMBA_IDENTIFICACAO_DO_CLIENTE`. O `confirm_gate` pergunta ao COM que campos faltam e,
se faltar algum, a encomenda nao se cria: pergunta-se um de cada vez. No fim o carrinho volta
com o botao dele, porque so um toque encomenda.

## Os valores nao ficam na conversa

O `turno.py` tira da janela o que o `separar` le como resposta, antes de o grafo gravar a
entrada: fica a `MARCA_DOS_DADOS`, e o texto vai no `TEXTOS_POR_GUARDAR`. Nenhum no o escreve no
estado, nenhuma frase o repete, e nenhum modelo o ve.

## O que nao e resposta

«cancelar», «falar com um colega», «ver carrinho» ou outro artigo seguem o caminho deles, e a
pergunta fecha-se: o «Confirmar» volta a faze-la. A excepcao sao as observacoes, em que quase
tudo e resposta.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from ...dados_do_cliente import TEXTOS_POR_GUARDAR
from ...guardas import regras
from ...saida import (
    BOTAO_APAGAR_DADOS,
    BOTAO_ESTE_NUMERO,
    BOTAO_NAO_APAGAR_DADOS,
    BOTAO_OUTRO_NUMERO,
    PREFIXO_DE_SALTAR,
    PREFIXO_DOS_DADOS,
)
from .apoio import (
    Dependencias,
    _avisos_com,
    _botao_do_turno,
    _mensagens_deste_turno,
    _ultima_resposta,
)
from .arestas import DADOS_COMPLETOS, DADOS_EM_FALTA, DADOS_INDISPONIVEIS
from .carrinho import _o_carrinho_outra_vez
from .guardado import pede_o_carrinho
from .leitura import (
    _CORTESIA,
    e_saudacao,
    intencao_por_regras,
    largou_o_carrinho,
    nao_quer_cancelar,
    pediu_cancelamento,
    quer_cancelar,
    sem_acento_minusculo,
)
from .perguntas import perguntar
from .textos import BOTAO_HUMANO, TEXTOS_DOS_DADOS

#: Os passos. Sao os campos do COM, menos o `outro_numero`, que tambem se guarda no `numero`.
OUTRO_NUMERO: Final = "outro_numero"
#: Os que o cliente pode saltar, por toque ou por escrito.
SALTAM_SE: Final = ("segundo_contacto", "email", "observacoes")

#: Durante quanto tempo o que o cliente escreve ainda responde a pergunta. *Proposta*. Passada
#: uma hora, um «Camisa azul» e um artigo, e nao um nome.
PRAZO_DA_PERGUNTA_S: Final = 3_600

#: As intencoes que nao largam a pergunta: respondem-se, e o cliente volta a ela.
_NAO_FECHAM: Final = ("info_loja", "encomenda", "pagamento_estado")

#: As do cliente que quer outra coisa, em vez de dizer o nome ou o numero.
_OUTRA_COISA: Final = ("humano", "info_loja", "comprar", "preco_stock", "encomenda", "pagamento_estado", "produto")

_APRESENTA_SE: Final = re.compile(
    r"^\W*(?:(?:ola|oi|bom dia|boa tarde|boa noite|sim)\W+)?"
    r"(?:(?:eu )?(?:chamo-me|me chamo|chamo me)|(?:o )?meu nome (?:completo )?(?:e|:)|nome(?: completo)?\s*:|(?:eu )?sou (?:o|a)|e (?:o|a))\s+"
)
#: Quem nao quer dizer. **Antes do cancelamento**: «não quero dar o nome» nao larga o carrinho.
_RECUSA: Final = re.compile(
    r"^\W*(?:nao|nao (?:digo|dou|tenho|sei|uso|e preciso|precisa(?:m)?|interessa)(?:\W.*)?|"
    r"(?:prefiro|preferia) nao(?:\W.*)?|sem nome|nao me apetece|nao (?:quero|queria)|"
    r"nao (?:quero|queria|vou|posso|gosto de|pretendo) (?:lhe |vos )?"
    r"(?:dar|dizer|partilhar|fornecer|mostrar|escrever|informar|por|deixar|identificar)\b.*)\W*$",
    re.DOTALL,
)
_SALTA: Final = re.compile(
    r"^\W*(?:nao|nada|nenhum[a]?|sem|salt\w+|passar?|avancar?|seguinte|nao (?:tenho|ha|quero|preciso|uso)"
    r"(?: (?:nada|nenhum[a]?|outro|email|mais|observac\w+|a acrescentar|a dizer|dar|dizer))*|"
    r"sem (?:observac\w+|email)|(?:e )?(?:so|tudo)(?: isso)?)"
    r"(?:\W+(?:obrigad[oa]|por favor|pfv))*\W*$"
)
#: A resposta escrita a «pode contactá-lo neste número?»: so palavras destas, e uma das que decidem.
_DO_SIM: Final = frozenset("sim ok okay claro certo este esse mesmo pode confirmo confirmar serve".split())
_A_VOLTA_DO_NUMERO: Final = _DO_SIM | frozenset(
    "nao outro um o e ser usa usar usem use podem quero prefiro tenho numero whatsapp do no por favor pfv "
    "obrigado obrigada proprio aqui".split()
)

_LETRA: Final = re.compile(r"[^\W\d_]")
#: O que ninguem se chama, e que um cliente escreve a meio. So a mensagem inteira.
_NAO_E_NOME: Final = frozenset(
    "sim ok okay claro certo confirmo confirmar confirma pode ser este esse mesmo outro numero telefone "
    "whatsapp nome qual quem como porque isso nada continuar seguinte feito pronto esta bem obrigado "
    "obrigada por favor meu minha o a e de do da eu aqui email saltar tudo ja entao".split()
)
_NIF: Final = re.compile(r"(?:\d{10}|\d{9}[A-Z]{2}\d{3})")
_TELEFONE: Final = re.compile(r"(?:\+|00)?\d{9,15}")
_EMAIL: Final = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
#: O tecto das palavras de um nome. *Proposta*. Acima dele e uma frase.
_PALAVRAS_DO_NOME: Final = 7

#: «apaguem os meus dados», «quero eliminar as minhas informações», «apaga o meu número».
_PEDE_APAGAR: Final = re.compile(
    r"\b(?<!nao )(?:apag|elimin|remov|exclu|delet|esquec)\w*(?:[- ](?:me|se))?(?: (?:ja|todos?|todas?))*"
    r" (?:(?:os|as|o|a|de) )?(?:todos? os |todas? as )?(?:meus?|minhas?) "
    r"(?:dados?|informac\w+|nome|numero|telefone|contactos?|email|nif|registos?|conversas?)\b"
)
_SIM: Final = re.compile(r"^\W*(?:sim|ok|quero|pode|podem|claro|apag\w+|confirmo)(?:\W+(?:quero|pode|podem|apagar|apaguem|tudo|os dados|por favor|pfv|obrigad[oa]))*\W*$")
_NAO: Final = re.compile(r"^\W*(?:nao|deixa(?: estar)?|esquece)(?:\W+(?:quero|apagar|apaguem|apague|obrigad[oa]|e preciso|por favor))*\W*$")


@dataclass(frozen=True, slots=True)
class Lida:
    """O que uma mensagem respondeu. `valor` so vive neste turno.

    `tipo`: `dado`, `whatsapp`, `saltado`, `outro`, `invalido` ou `recusa`.
    """

    tipo: str
    campo: str
    valor: str | None = None


# ---------------------------------------------------------------- a leitura


def pede_apagar(texto: str) -> bool:
    """Se o cliente pediu, com todas as letras, para apagar os dados dele."""
    return bool(_PEDE_APAGAR.search(sem_acento_minusculo(texto)))


def _e_uma_ordem(texto: str) -> bool:
    """O que manda sempre, mesmo a meio das observacoes."""
    return (
        quer_cancelar(texto)
        or largou_o_carrinho(texto)
        or nao_quer_cancelar(texto)
        or pede_apagar(texto)
        or intencao_por_regras(texto) == "humano"
        or bool(re.match(r"^\W*(?:ver|mostrar?) (?:o )?(?:meu )?carrinho\W*$", sem_acento_minusculo(texto)))
    )


def _quer_outra_coisa(texto: str) -> bool:
    return (
        _e_uma_ordem(texto)
        or pediu_cancelamento(texto)
        or pede_o_carrinho(texto)
        or intencao_por_regras(texto) in _OUTRA_COISA
    )


def _nome(texto: str) -> tuple[str | None, bool]:
    """`(nome, apresentou-se)`. O COM volta a conferi-lo, e e ele que decide."""
    limpo = re.sub(r"\s+", " ", texto).strip(" .,!;:\n\t")
    # Os acentos tiram-se letra a letra, e as posicoes sao as mesmas.
    achado = _APRESENTA_SE.match(sem_acento_minusculo(limpo))
    if achado is not None:
        limpo = limpo[achado.end() :].strip(" .,!;:")
    palavras = re.findall(r"[a-z]+", sem_acento_minusculo(limpo))
    serve = (
        len(_LETRA.findall(limpo)) >= 2
        and not re.search(r"[\d@/?]", limpo)
        and len(limpo.split()) <= _PALAVRAS_DO_NOME
        and not all(p in _NAO_E_NOME for p in palavras)
        and palavras[:1] != ["nao"]
    )
    return (limpo if serve else None), achado is not None


def _que_numero(dito: str) -> str | None:
    """`whatsapp`, `outro` ou `None`, do que se escreveu em vez de tocar."""
    palavras = set(re.findall(r"[a-z]+", dito))
    if not palavras or palavras - _A_VOLTA_DO_NUMERO or re.search(r"[\d?]", dito):
        return None
    if palavras & {"outro", "nao"}:
        return "outro"
    return "whatsapp" if palavras & _DO_SIM else None


def _compacto(texto: str) -> str:
    return re.sub(r"[\s().-]", "", texto)


def _ler_nome(texto: str) -> Lida | None:
    nome, apresentou_se = _nome(texto)
    if nome is not None and apresentou_se:
        return Lida("dado", "nome", nome)
    if _RECUSA.match(sem_acento_minusculo(texto)):
        return Lida("recusa", "nome")
    if _quer_outra_coisa(texto) or len(texto.split()) > _PALAVRAS_DO_NOME:
        return None
    return Lida("invalido", "nome") if nome is None or e_saudacao(texto) else Lida("dado", "nome", nome)


def _ler_numero(texto: str, passo: str) -> Lida | None:
    dito = sem_acento_minusculo(texto)
    if _TELEFONE.fullmatch(_compacto(texto)):
        return Lida("dado", "numero", texto)
    qual = _que_numero(dito)
    if passo == "numero" and qual is not None:
        return Lida(qual, "numero")
    if passo == OUTRO_NUMERO:
        if _RECUSA.match(dito):
            return Lida("recusa", "numero")
        if qual == "whatsapp" and {"este", "esse", "mesmo", "whatsapp"} & set(dito.split()):
            return Lida(qual, "numero")
    if _quer_outra_coisa(texto):
        return None
    # Quem corrige o nome a seguir: «Ana», e logo depois «Ana Maria da Costa».
    nome, apresentou_se = _nome(texto)
    ditas = set(re.findall(r"[a-z]+", dito))
    if nome is not None and (apresentou_se or (len(nome.split()) > 1 and not ditas & _DO_NUMERO)):
        return Lida("dado", "nome", nome)
    return Lida("invalido", "numero")


#: Palavras que so se dizem a falar do numero, e nunca num nome.
_DO_NUMERO: Final = _NAO_E_NOME - {"o", "a", "e", "de", "do", "da", "por"}


def ler_resposta(passo: str, texto: str) -> Lida | None:
    """O que o texto responde a pergunta do `passo`, ou `None` se fala de outra coisa."""
    if not texto.strip():
        return None
    dito = sem_acento_minusculo(texto)
    if passo == "nif":
        # Antes das guardas: o NIF de uma pessoa tem a forma do numero do bilhete dela.
        nif = re.sub(r"^nif\W*", "", dito)
        if _NIF.fullmatch(_compacto(nif).upper()):
            return Lida("dado", "nif", nif)
    if regras.veredicto_por_regras(texto) not in (None, "ok"):
        return None
    if passo == "nome":
        return _ler_nome(texto)
    if passo in ("numero", OUTRO_NUMERO):
        return _ler_numero(texto, passo)
    if passo == "nif":
        if _RECUSA.match(dito):
            return Lida("recusa", "nif")
        return None if _quer_outra_coisa(texto) else Lida("invalido", "nif")
    if passo in SALTAM_SE:
        if _SALTA.match(dito):
            return Lida("saltado", passo)
        if passo == "observacoes":
            return None if _e_uma_ordem(texto) else Lida("dado", passo, texto)
        if passo == "email" and (achado := _EMAIL.search(texto)):
            return Lida("dado", passo, achado.group().strip(".,;"))
        if passo == "segundo_contacto" and _TELEFONE.fullmatch(_compacto(texto)):
            return Lida("dado", passo, texto)
        return None if _quer_outra_coisa(texto) else Lida("invalido", passo)
    return None


# ------------------------------------------------------- a pergunta em aberto


def _aberta(estado: Mapping[str, Any], turn_id: Any, agora: float) -> Mapping[str, Any] | None:
    """A pergunta a que este turno responde. A de antes, se o turno se repete."""
    pergunta = estado.get("identificacao") or {}
    if pergunta.get("mudado_em") == turn_id:
        pergunta = pergunta.get("antes") or {}
    vale = pergunta.get("passo") and agora - float(pergunta.get("em") or 0) <= PRAZO_DA_PERGUNTA_S
    return pergunta if vale else None


def separar(
    guardado: Mapping[str, Any], turn_id: str, textos: Sequence[str], agora: float
) -> tuple[bool, ...]:
    """Quais dos textos de um lote sao dados do cliente. O `turno.py` tira-os da janela.

    `guardado` sao os valores do *checkpoint*, antes de o turno correr.
    """
    aberta = _aberta(guardado, turn_id, agora)
    if aberta is None:
        return (False,) * len(textos)
    return tuple(ler_resposta(aberta["passo"], t) is not None for t in textos)


def _respostas(deps: Dependencias, estado: Mapping[str, Any]) -> list[Lida]:
    aberta = _aberta(estado, estado["turn_id"], deps.relogio())
    por_guardar = TEXTOS_POR_GUARDAR.get()
    if aberta is None or not por_guardar:
        return []
    ordem = [i for i in estado.get("mensagens_do_turno") or () if i in por_guardar]
    return [lida for i in ordem if (lida := ler_resposta(aberta["passo"], por_guardar[i])) is not None]


def so_dados(estado: Mapping[str, Any]) -> bool:
    """Se tudo o que o cliente escreveu neste turno ja saiu da janela."""
    do_turno = estado.get("mensagens_do_turno") or ()
    por_guardar = TEXTOS_POR_GUARDAR.get()
    return bool(do_turno) and all(i in por_guardar for i in do_turno)


def fala_dos_dados(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se o texto e nosso, diga o modelo de guarda o que disser."""
    return deps.dados_do_cliente is not None and (
        pede_apagar(texto) or _responde_ao_apagar(estado, texto) is not None
    )


def _responde_ao_apagar(estado: Mapping[str, Any], texto: str) -> bool | None:
    """`True` ou `False` escritos logo a seguir a nossa pergunta; `None` se nao e resposta."""
    if not _ultima_resposta(estado).rstrip().endswith(TEXTOS_DOS_DADOS["apagar"]):
        return None
    dito = sem_acento_minusculo(texto)
    return True if _SIM.match(dito) else False if _NAO.match(dito) else None


# ------------------------------------------------------------- o `classify`


async def no_classify(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta de um turno sobre os dados do cliente, ou `None`. Sem modelo, e tambem degradado."""
    if deps.dados_do_cliente is None:
        return None
    botao = _botao_do_turno(estado)
    if botao in (BOTAO_APAGAR_DADOS, BOTAO_NAO_APAGAR_DADOS):
        return await _apagar(deps, estado, botao == BOTAO_APAGAR_DADOS)
    if botao.startswith(PREFIXO_DOS_DADOS):
        return {"intent": "confirmar"}
    if botao:
        return None
    textos = [] if so_dados(estado) else _mensagens_deste_turno(estado)
    if _respostas(deps, estado) and not any(_e_uma_ordem(t) for t in textos):
        return {"intent": "confirmar"}
    if estado.get("input_kind") not in ("text", "audio"):
        return None
    if any(pede_apagar(t) for t in textos):
        return {"intent": "outro", "apagar_dados": "perguntar", "identificacao": None}
    ditas = {r for t in textos if (r := _responde_ao_apagar(estado, t)) is not None}
    return await _apagar(deps, estado, ditas.pop()) if len(ditas) == 1 else None


async def _apagar(deps: Dependencias, estado: Mapping[str, Any], quer: bool) -> dict[str, Any]:
    desfecho = "fica"
    if quer:
        try:
            await _chamar(deps, estado, "apagar")
            desfecho = "apagados"
        except Exception:  # noqa: BLE001 — a porta ja o registou, e diz-se ao cliente
            desfecho = "por_apagar"
    return {"intent": "outro", "apagar_dados": desfecho, "identificacao": None}


def fechar_a_pergunta(estado: Mapping[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """O cliente mudou de assunto: o que escrever a seguir ja nao e o nome dele."""
    aberta = estado.get("identificacao") or {}
    if (
        not aberta.get("passo")
        or "identificacao" in delta
        or delta.get("intent") in (*_NAO_FECHAM, "confirmar")
    ):
        return delta
    return dict(delta, identificacao=_fechada(estado, aberta))


def resposta_ao_apagar(estado: Mapping[str, Any]) -> tuple[str, tuple[str, ...]] | None:
    """`(texto, botoes)` do `safe_reply`, ou `None` se o turno nao falou disto."""
    desfecho = estado.get("apagar_dados")
    if desfecho is None:
        return None
    if desfecho == "perguntar":
        return TEXTOS_DOS_DADOS["apagar"], (BOTAO_APAGAR_DADOS, BOTAO_NAO_APAGAR_DADOS)
    return TEXTOS_DOS_DADOS[desfecho], (BOTAO_HUMANO,) if desfecho == "por_apagar" else ()


# --------------------------------------------------------- o `confirm_gate`


async def _chamar(deps: Dependencias, estado: Mapping[str, Any], accao: str, **campos: Any) -> Any:
    return await asyncio.to_thread(
        getattr(deps.dados_do_cliente, accao),
        tenant_id=estado["tenant_id"],
        contact_id=estado["contact_id"],
        turn_id=estado["turn_id"],
        **campos,
    )


async def largar_observacoes(deps: Dependencias, estado: Mapping[str, Any]) -> None:
    """O pedido que as observacoes acompanhavam largou-se. Se o COM nao responde, vencem sozinhas numa hora."""
    if deps.dados_do_cliente is None or not estado.get("identificacao"):
        return
    try:
        await _chamar(deps, estado, "largar_observacoes")
    except Exception:  # noqa: BLE001 — a porta ja o registou
        pass


def _do_toque(aberta: Mapping[str, Any], botao: str) -> Lida | None:
    """O toque vale enquanto a pergunta dele esta aberta; um antigo nao guarda nada."""
    passo = aberta["passo"]
    if passo in ("numero", OUTRO_NUMERO):
        if botao == BOTAO_ESTE_NUMERO:
            return Lida("whatsapp", "numero")
        if botao == BOTAO_OUTRO_NUMERO:
            return Lida("outro", "numero")
    if passo in SALTAM_SE and botao == f"{PREFIXO_DE_SALTAR}{passo}":
        return Lida("saltado", passo)
    return None


async def tratar(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `confirm_gate` num turno que responde a uma pergunta destas, ou `None`."""
    if deps.dados_do_cliente is None:
        return None
    aberta = _aberta(estado, estado["turn_id"], deps.relogio())
    if aberta is None:
        return None
    botao = _botao_do_turno(estado)
    if botao:
        toque = _do_toque(aberta, botao)
        respostas = [] if toque is None else [toque]
    else:
        respostas = _respostas(deps, estado)
    if not respostas:
        return None
    passo = aberta["passo"]
    # Vale a ultima resposta util: quem escreveu dois nomes seguidos corrigiu o primeiro.
    uteis = [r for r in respostas if r.tipo not in ("invalido", "recusa")]
    lida = (uteis or respostas)[-1]
    notas = _notas(estado, passo, respostas, lida)
    if lida.tipo == "recusa":
        deps.dados_do_cliente.avisar("recusa")
        return _pergunta(deps, estado, aberta, passo, "recusa", *notas)
    if lida.tipo == "invalido":
        return _pergunta(deps, estado, aberta, passo, "invalido", *notas)
    if lida.tipo == "outro":
        return _pergunta(deps, estado, aberta, OUTRO_NUMERO, None, *notas)
    try:
        guardado = await _chamar(
            deps, estado, "guardar", campo=lida.campo, resposta=lida.tipo, valor=lida.valor
        )
        falta = await _chamar(deps, estado, "falta") if guardado else ()
    except Exception:  # noqa: BLE001 — a porta ja o registou. Nao se avanca (criterio «Transitoria»)
        return _pergunta(deps, estado, aberta, passo, "falha")
    if not guardado:
        return _pergunta(deps, estado, aberta, passo, "invalido", *notas)
    if falta:
        return _pergunta(deps, estado, aberta, falta[0], None, *notas)
    # O carrinho pode ter passado da meia hora dele enquanto o cliente respondia. Volta na mesma:
    # e proposto outra vez, ao preco de agora, e mudar ou largar o carrinho fechava a pergunta.
    carrinho = estado.get("cart")
    if isinstance(carrinho, Mapping):
        carrinho = dict(carrinho, expira_at=deps.relogio() + deps.ttl_do_carrinho_s)
    return {
        **await _o_carrinho_outra_vez(deps, dict(estado, cart=carrinho), DADOS_COMPLETOS),
        "identificacao": {**_fechada(estado, aberta), "notas": notas},
    }


def _notas(
    estado: Mapping[str, Any], passo: str, respostas: Sequence[Lida], lida: Lida
) -> tuple[str, ...]:
    nomes = {r.valor for r in respostas if r.campo == "nome" and r.tipo == "dado"}
    trocou = lida.campo == "nome" and lida.tipo == "dado" and (len(nomes) > 1 or passo != "nome")
    # As outras mensagens do lote nao se perdem caladas (I1).
    ids = [i for i in estado.get("mensagens_do_turno") or () if i not in TEXTOS_POR_GUARDAR.get()]
    por_tratar = bool(ids) and any(
        not (e_saudacao(t) or _CORTESIA.match(sem_acento_minusculo(t)))
        for t in _mensagens_deste_turno(dict(estado, mensagens_do_turno=ids))
    )
    return (*(("nome_trocado",) if trocou else ()), *(("outra_mensagem",) if por_tratar else ()))


def _fechada(estado: Mapping[str, Any], aberta: Mapping[str, Any]) -> dict[str, Any]:
    """Sem pergunta aberta, com a de antes a mao para o turno que se repita."""
    return {"mudado_em": estado["turn_id"], "antes": {"passo": aberta["passo"], "em": aberta["em"]}}


def _pergunta(
    deps: Dependencias,
    estado: Mapping[str, Any],
    aberta: Mapping[str, Any],
    passo: str,
    motivo: str | None,
    *notas: str,
) -> dict[str, Any]:
    delta: dict[str, Any] = {
        "avisos": _avisos_com(estado, DADOS_EM_FALTA),
        "identificacao": {
            **_fechada(estado, aberta),
            "passo": passo,
            "em": deps.relogio(),
            "motivo": motivo,
            "notas": notas,
        },
    }
    carrinho = estado.get("cart")
    if isinstance(carrinho, Mapping) and float(carrinho.get("expira_at", 0)) > deps.relogio():
        # Quem esta a responder ainda quer o carrinho, como no meio de pagamento.
        delta["cart"] = dict(carrinho, expira_at=deps.relogio() + deps.ttl_do_carrinho_s)
    return delta


async def antes_da_encomenda(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O que falta saber do cliente que tocou num «Confirmar» valido, ou `None` para seguir."""
    if deps.dados_do_cliente is None:
        return None
    try:
        falta = await _chamar(deps, estado, "falta")
    except Exception:  # noqa: BLE001 — a porta ja o registou; sem saber, nao se encomenda
        return {"avisos": _avisos_com(estado, DADOS_INDISPONIVEIS)}
    if not falta:
        return None
    return _pergunta(deps, estado, {"passo": None, "em": 0}, falta[0], None)


# --------------------------------------------------------------- o `compose`


def notas_do_turno(estado: Mapping[str, Any]) -> list[dict[str, Any]]:
    """O que se diz antes do carrinho que voltou completo."""
    notas = (estado.get("identificacao") or {}).get("notas") or ()
    return [{"type": "text", "text": TEXTOS_DOS_DADOS[nota]} for nota in notas]


def blocos_da_pergunta(estado: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """A pergunta aberta, com o motivo de se repetir e os botoes dela. **Nunca repete um valor.**"""
    pergunta = estado.get("identificacao") or {}
    passo, motivo = pergunta["passo"], pergunta.get("motivo")
    textos = [TEXTOS_DOS_DADOS[nota] for nota in pergunta.get("notas") or ()]
    if motivo == "falha":
        textos.append(TEXTOS_DOS_DADOS["falha"])
    else:
        campo = "numero" if passo == OUTRO_NUMERO else passo
        textos.append(TEXTOS_DOS_DADOS[passo if motivo is None else f"{campo}_{motivo}"])
    blocos = [{"type": "text", "text": "\n".join(textos)}]
    if motivo == "recusa":
        blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
    elif passo == "numero":
        blocos.append(perguntar("numero_do_cliente", ids=(BOTAO_ESTE_NUMERO, BOTAO_OUTRO_NUMERO)))
    elif passo == OUTRO_NUMERO:
        blocos.append(perguntar("numero_do_cliente", ids=(BOTAO_ESTE_NUMERO,)))
    elif passo in SALTAM_SE:
        blocos.append(perguntar("dado_opcional", ids=(f"{PREFIXO_DE_SALTAR}{passo}",)))
    return tuple(blocos)
