"""O carrinho guardado no COM (KAM-393): guarda-lo, larga-lo e traze-lo de volta.

So com `KAMBA_CARRINHO_GUARDADO`, que so vale com o carrinho de varias linhas. O *checkpoint*
guarda o carrinho da conversa meia hora (`ttl_do_carrinho_s`); passada ela, quem o tem e o COM.

**Trazer de volta nunca mostra o que se guardou**: o que volta entra como ponto de partida do
`mostrar_outra_vez`, que o propoe ao COM linha a linha. O preco, o stock, o total e o botao sao
os de agora, e o que ja nao se vende sai com a razao dita. Leva sempre um rascunho novo: os
botoes de antes citam outro `cart_id`, e nenhum cria a encomenda.

**Guardar nunca tira a resposta ao cliente.** Se o COM falha, o carrinho desta conversa continua
bom, a porta regista a falha e a alteracao seguinte volta a guardar.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any, Final

from ...saida import (
    PREFIXO_DA_ZONA,
    PREFIXO_DO_BAIRRO,
    PREFIXO_DO_MODO,
    PREFIXO_DE_LARGAR,
    PREFIXO_DE_RETOMAR_CARRINHO,
    PREFIXO_DO_MEIO,
    meio_e_referencia,
)
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from ...validador.render import PREFIXO_DO_PONTO, Oferta
from .apoio import (
    Dependencias,
    _avisos_com,
    _botao_do_turno,
    _mensagens_deste_turno,
    registar_entrada,
)
from .arestas import (
    ARTIGO_FORA_DA_LOJA,
    CARRINHO_GUARDADO,
    CARRINHO_LARGADO,
    CARRINHO_VAZIO,
    FALHA_DE_MOMENTO,
    LISTA_ANTIGA,
    PEDIDO_POR_VERIFICAR,
)
from .leitura import _CORTESIA, e_saudacao, sem_acento_minusculo
from .perguntas import pergunta_do_id

#: Os botoes do lembrete, que o COM escreve (`services/com/src/carrinhos/lembrete.ts`).
_DO_LEMBRETE: Final = re.compile(
    rf"(?P<prefixo>{re.escape(PREFIXO_DE_RETOMAR_CARRINHO)}|{re.escape(PREFIXO_DE_LARGAR)})"
    r"(?P<id>[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})"
)

#: O que o cliente escreve a pedir o carrinho que deixou. O «carrinho de …» e um artigo da loja.
_PEDE_O_CARRINHO: Final = re.compile(
    r"\b(?:ver|mostra\w*(?:-me)?|retom\w+|continuar|recuper\w+|onde esta|cade) (?:com )?(?:o )?(?:meu )?carrinho\b(?! d[eao]s?\b)"
    r"|\bo que (?:tenho|tinha|esta|estava) no (?:meu )?carrinho\b"
    r"|^\W*(?:e )?(?:o )?(?:meu )?carrinho\W*$"
    r"|^\W*(?:quero )?(?:finaliz\w+|continuar|retomar|acabar|terminar) (?:com )?a (?:minha )?compra\W*$"
)

#: O que se escreve **em resposta ao lembrete**, em vez de tocar. So a mensagem inteira, e so
#: quando o COM diz que ele foi a ultima coisa que o cliente recebeu.
_QUER: Final = r"sim|ok|okay|claro|certo|esta bem|pode ser|quero|queria|ver|confirm\w+|finaliz\w+|continuar|comprar"
_VOLTAS: Final = r"ainda|eu|sim|por favor|pfv|(?:muito )?obrigad[oa]"
_ACEITA_O_LEMBRETE: Final = re.compile(
    rf"^\W*(?:(?:{_VOLTAS})\W+)*(?:{_QUER})(?:\W+(?:{_QUER}|{_VOLTAS}|o carrinho|a compra))*\W*$"
)
#: O `larg` fica: ha lembretes ja entregues com o botao antigo, «Largar carrinho» (KAM-471).
_RECUSA_O_LEMBRETE: Final = re.compile(
    r"^\W*(?:nao|ja nao|deixa estar|esquece|larg\w+|esvazi\w+)"
    r"(?:\W+(?:nao|quero|mais|nada|isso|preciso|por favor|pfv|(?:muito )?obrigad[oa]))*\W*$"
)


def resposta_ao_lembrete(texto: str) -> str | None:
    """O prefixo do botao do lembrete que o texto escolhe, ou `None`."""
    dito = sem_acento_minusculo(texto)
    if _RECUSA_O_LEMBRETE.match(dito):
        return PREFIXO_DE_LARGAR
    return PREFIXO_DE_RETOMAR_CARRINHO if _ACEITA_O_LEMBRETE.match(dito) else None


def botao_do_lembrete(botao: str) -> tuple[str, str] | None:
    """`(prefixo, guardado_id)` de um botao do lembrete, ou `None`."""
    lido = _DO_LEMBRETE.fullmatch(botao)
    return None if lido is None else (lido["prefixo"], lido["id"].lower())


def pede_o_carrinho(texto: str) -> bool:
    return bool(_PEDE_O_CARRINHO.search(sem_acento_minusculo(texto)))


async def _chamar(deps: Dependencias, estado: Mapping[str, Any], accao: str, **campos: Any) -> Any:
    return await asyncio.to_thread(
        getattr(deps.carrinhos_guardados, accao),
        tenant_id=estado["tenant_id"],
        contact_id=estado["contact_id"],
        turn_id=estado["turn_id"],
        **campos,
    )


async def guardar(
    deps: Dependencias, estado: Mapping[str, Any], carrinho: Mapping[str, Any], anterior: Any
) -> dict[str, Any]:
    """`{"guardado_id": …}` para o `cart`, depois de o guardar. Vazio com a flag desligada.

    Leva `substituiu` no turno em que este carrinho tomou o lugar de outro ainda guardado: fica
    no `cart`, porque a segunda volta do mesmo turno ja nao o encontra.

    `anterior` e o carrinho a que este sucede: com o id dele o COM muda o mesmo registo, e sem
    ele abre um novo, que substitui o que la estiver. Um turno repetido leva o id da primeira
    volta, que ja esta no *checkpoint*.
    """
    if deps.carrinhos_guardados is None:
        return {}
    no_estado = estado.get("cart") or {}
    repetido = no_estado.get("mudado_em") == estado["turn_id"]
    origem = no_estado if repetido else anterior or {}
    guardado_id = origem.get("guardado_id")
    precos = carrinho.get("precos") or {}
    try:
        novo, substituiu = await _chamar(
            deps,
            estado,
            "guardar",
            guardado_id=guardado_id,
            draft_id=carrinho["draft_id"],
            total_minor=carrinho["total_minor"],
            linhas=tuple((str(l["sku"]), int(l["qty"]), precos.get(l["sku"])) for l in carrinho["linhas"]),
        )
    except Exception:  # noqa: BLE001 — a porta ja o registou, e o carrinho da conversa continua
        novo, substituiu = guardado_id, False
    substituiu = substituiu or (repetido and bool(no_estado.get("substituiu")))
    return {
        **({} if novo is None else {"guardado_id": novo}),
        **({"substituiu": True} if substituiu else {}),
    }


async def largar(deps: Dependencias, estado: Mapping[str, Any], guardado_id: str | None = None) -> bool:
    """Larga o guardado (o aberto, sem id). `False` tambem quando o COM nao respondeu.

    shortcut: um COM que falha duas vezes deixa o carrinho guardado. O cliente que o largou pode
    receber o lembrete, e a conversa seguinte pode voltar a oferecer-lho; dos dois sitios se
    larga com um toque. Revê-se se o registo `drop-cart_por_responder` aparecer fora das
    instalacoes.
    """
    if deps.carrinhos_guardados is None:
        return False
    for _ in range(2):
        try:
            return bool(await _chamar(deps, estado, "largar", guardado_id=guardado_id))
        except Exception:  # noqa: BLE001 — a porta ja o registou
            continue
    return False


async def ler_o_guardado(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O guardado na forma do `cart`, **por revalidar**: sem `cart_id`, sem total que se cite.

    Levanta se o COM nao responder.
    """
    return _como_carrinho(deps, estado, await _chamar(deps, estado, "ler"))


def _como_carrinho(deps: Dependencias, estado: Mapping[str, Any], lido: Any) -> dict[str, Any] | None:
    if lido is None:
        return None
    linhas = tuple(l for l in lido.linhas if _mostra_se(l))
    if not linhas:
        return None
    # As que faltam: a loja apagou o artigo, ou deu-lhe um nome que nao se pode mostrar.
    faltam = bool(lido.apagadas) or len(linhas) < len(lido.linhas)
    return {
        "cart_id": "",
        "guardado_id": lido.guardado_id,
        "linhas": tuple({"sku": l.sku, "qty": l.qty} for l in linhas),
        "ofertas": tuple({"sku": l.sku, "nome": l.nome, "preco_tipo": l.preco_tipo} for l in linhas),
        "precos": {l.sku: l.preco_minor for l in linhas if l.preco_minor is not None},
        "total_minor": None if faltam else lido.total_minor,
        "faltam_artigos": faltam,
        "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
        "retomado_em": estado["turn_id"],
        # KAM-413: quem volta ao que deixou continua dali, sem sugestoes.
        "sugestao": {"turno": 0, "skus": ()},
    }


def _mostra_se(linha: Any) -> bool:
    """Se o *renderer* aceita a linha: um nome que ele recusa prendia a resposta toda (KAM-032)."""
    try:
        Oferta(sku=linha.sku, nome=linha.nome, preco_tipo=linha.preco_tipo)
    except ValueError:
        return False
    return True


def _trazido(estado: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """O carrinho que este turno trouxe, ou `None`.

    Tambem quando se repete sobre o *checkpoint* dele, em que o trazido e o de `antes`.
    """
    carrinho = estado.get("cart") or {}
    origem = (carrinho.get("antes") or {}) if carrinho.get("mudado_em") == estado["turn_id"] else carrinho
    return origem if origem.get("retomado_em") == estado["turn_id"] else None


def _tem_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se o da conversa ainda manda: o vivo, o que este turno mudou ou encomendou, e o que pode
    ter virado encomenda ha pouco."""
    from .linhas import carrinho_vivo

    carrinho = estado.get("cart") or {}
    return (
        carrinho_vivo(deps, estado) is not None
        or estado["turn_id"] in (carrinho.get("mudado_em"), carrinho.get("draft_gasto"))
        or por_verificar(deps, estado)
    )


def por_verificar(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se a encomenda do carrinho da conversa pode ter nascido ha pouco, sem se saber."""
    carrinho = estado.get("cart") or {}
    return bool(carrinho.get("criacao_incerta")) and float(carrinho.get("expira_at", 0)) > deps.relogio()


def _volta_ao_carrinho(estado: Mapping[str, Any]) -> bool:
    """Se o turno e so uma saudacao, um pedido do carrinho, ou o «Confirmar» de um ja vencido."""
    botao = _botao_do_turno(estado)
    do_meio = meio_e_referencia(PREFIXO_DO_MEIO, botao)
    if do_meio is not None:
        # KAM-400: «como quer pagar?» tambem confirma. Com o pedido ja criado, muda-lhe o meio.
        carrinho = estado.get("cart") or {}
        return not (carrinho.get("cart_id") == do_meio[1] and carrinho.get("draft_gasto"))
    if botao:
        # O `confirm:` de um orcamento nao e do carrinho, seja o de agora ou um antigo (KAM-123).
        # O do ponto de levantamento (KAM-397) so existe com um carrinho a vista.
        if botao.startswith((PREFIXO_DO_PONTO, PREFIXO_DO_MODO, PREFIXO_DA_ZONA, PREFIXO_DO_BAIRRO)):
            return True
        return botao.startswith(PREFIXO_DE_CONFIRMACAO) and pergunta_do_id(botao) != "orcamento"
    if estado.get("input_kind") not in ("text", "audio"):
        return False
    textos = _mensagens_deste_turno(estado)
    chamam = [e_saudacao(t) or pede_o_carrinho(t) for t in textos]
    # Quem saudou e pediu outra coisa no mesmo lote quer a outra coisa.
    return any(chamam) and all(
        c or _CORTESIA.match(sem_acento_minusculo(t)) for c, t in zip(chamam, textos, strict=True)
    )


def _pede_o_carrinho_no_turno(estado: Mapping[str, Any]) -> bool:
    return (
        not _botao_do_turno(estado)
        and _volta_ao_carrinho(estado)
        and any(pede_o_carrinho(t) for t in _mensagens_deste_turno(estado))
    )


def _responde_ao_lembrete_no_turno(estado: Mapping[str, Any]) -> str | None:
    if _botao_do_turno(estado) or estado.get("input_kind") not in ("text", "audio"):
        return None
    lidas = {
        resposta_ao_lembrete(t)
        for t in _mensagens_deste_turno(estado)
        if not _CORTESIA.match(sem_acento_minusculo(t))
    }
    return lidas.pop() if len(lidas) == 1 else None


async def retomar_no_classify(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `classify` de um turno que traz o carrinho de volta, ou `None`.

    Os toques `cart:*` nao passam por aqui: ja vao ao `cart_build`, que os resolve. Com o modelo
    em baixo a frase vai ao menu, como todas. **Se o COM nao responde, uma saudacao segue como se
    nao houvesse carrinho**: tem resposta sem ele. Quem pediu o carrinho com todas as letras vai
    ao `cart_build` na mesma, que lhe diz que esta vazio ou que nao o conseguiu ler.

    A resposta escrita ao lembrete vale pelo toque no botao dele, como as do KAM-458.
    """
    if deps.carrinhos_guardados is None or estado.get("degradado"):
        return None
    if _trazido(estado) is not None:
        return {"intent": "comprar"}
    from .menu import so_saudou

    if deps.menu_de_entrada and so_saudou(estado):
        return None  # KAM-383: a saudacao oferece o carrinho num botao, e nao o abre
    resposta = _responde_ao_lembrete_no_turno(estado)
    if not (resposta or _volta_ao_carrinho(estado)) or _tem_carrinho(deps, estado):
        return None
    pediu = {"intent": "comprar"} if _pede_o_carrinho_no_turno(estado) else None
    try:
        lido = await _chamar(deps, estado, "ler")
    except Exception:  # noqa: BLE001 — a porta ja o registou
        return pediu
    if resposta is not None and lido is not None and lido.lembrado:
        return {"intent": "comprar", "botao": f"{resposta}{lido.guardado_id}", "input_kind": "interactive"}
    if not _volta_ao_carrinho(estado):
        return None  # um «sim» que nao responde ao lembrete segue as regras de sempre
    guardado = _como_carrinho(deps, estado, lido)
    if guardado is None:
        return pediu
    return {"intent": "comprar", "cart": guardado, "stage": "awaiting_confirm"}


async def tratar_o_guardado(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `cart_build` quando o turno e sobre o carrinho guardado, ou `None`."""
    if deps.carrinhos_guardados is None:
        return None
    if _trazido(estado) is not None:
        return await _mostrar(deps, estado)
    botao = _botao_do_turno(estado)
    lembrete = botao_do_lembrete(botao)
    if lembrete is not None and lembrete[0] == PREFIXO_DE_LARGAR:
        return await _largar_pelo_lembrete(deps, estado, lembrete[1])

    from .linhas import mostrar_outra_vez, toque_do_carrinho

    pediu = lembrete is not None or _pede_o_carrinho_no_turno(estado)
    if not pediu and toque_do_carrinho(botao) is None:
        return None
    if lembrete is not None and por_verificar(deps, estado):
        return {"avisos": _avisos_com(estado, PEDIDO_POR_VERIFICAR)}
    if _tem_carrinho(deps, estado):
        # Os toques do carrinho a vista sao os de sempre; o do lembrete mostra-o.
        return None if lembrete is None else await mostrar_outra_vez(deps, estado)
    try:
        guardado = await ler_o_guardado(deps, estado)
    except Exception:  # noqa: BLE001 — a porta ja o registou
        return {"avisos": _avisos_com(estado, FALHA_DE_MOMENTO)}
    if guardado is None:
        if botao:
            registar_entrada(deps, estado, "opcao_expirada")
        return {"avisos": _avisos_com(estado, CARRINHO_VAZIO)} if pediu else None
    return await _mostrar(deps, dict(estado, cart=guardado))


async def _mostrar(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    from .entrega import toque_na_entrega
    from .linhas import mostrar_outra_vez, toque_no_ponto, tratar_a_entrega

    trazido = _trazido(estado) or {}
    faltam = (ARTIGO_FORA_DA_LOJA,) if trazido.get("faltam_artigos") else ()
    # O ponto nao se guarda (KAM-397): vale o que o cliente tocar agora, ou pergunta-se.
    ponto = toque_no_ponto(_botao_do_turno(estado)) if deps.pontos else None
    # KAM-395: a modalidade e a morada tambem nao, e um toque numa zona vale para este carrinho.
    da_entrega = toque_na_entrega(_botao_do_turno(estado)) if deps.entrega else None
    delta = (
        await mostrar_outra_vez(deps, estado, CARRINHO_GUARDADO, *faltam, ponto=ponto)
        if da_entrega is None
        else await tratar_a_entrega(deps, estado, da_entrega, CARRINHO_GUARDADO, *faltam)
    )
    if "cart" in delta or (estado.get("cart") or {}).get("cart_id"):
        return delta
    # O COM caiu ou recusou a proposta entre as duas chamadas. O carrinho por revalidar nao fica na conversa: continua
    # guardado, e a volta seguinte le-o outra vez.
    return {
        "avisos": _avisos_com(estado, FALHA_DE_MOMENTO),
        "cart": None,
        "stage": "browsing",
        "ultima_oferta": None,
    }


async def _largar_pelo_lembrete(
    deps: Dependencias, estado: Mapping[str, Any], guardado_id: str
) -> dict[str, Any]:
    """«Esvaziar carrinho»: larga **o do lembrete**, e nunca um que o cliente fez depois."""
    from .linhas import carrinho_vivo, mostrar_outra_vez

    vivo = carrinho_vivo(deps, estado)
    e_o_da_conversa = (estado.get("cart") or {}).get("guardado_id") == guardado_id
    if e_o_da_conversa and por_verificar(deps, estado):
        return {"avisos": _avisos_com(estado, PEDIDO_POR_VERIFICAR)}
    try:
        largado = bool(await _chamar(deps, estado, "largar", guardado_id=guardado_id))
        outro = None if largado or vivo is not None else await ler_o_guardado(deps, estado)
    except Exception:  # noqa: BLE001 — a porta ja o registou
        # Nada se larga so deste lado: o carrinho voltava na conversa seguinte.
        return {"avisos": _avisos_com(estado, FALHA_DE_MOMENTO)}
    if vivo is not None and not e_o_da_conversa:
        return await mostrar_outra_vez(deps, estado, LISTA_ANTIGA)
    if outro is not None:
        # O botao e de um carrinho anterior, e ha outro guardado: esse mostra-se, e nao se larga.
        return await _mostrar(deps, dict(estado, cart=outro))
    if vivo is not None or largado:
        return {
            "avisos": _avisos_com(estado, CARRINHO_LARGADO),
            "cart": None,
            "stage": "browsing",
            "ultima_oferta": None,
        }
    return {"avisos": _avisos_com(estado, CARRINHO_VAZIO)}
