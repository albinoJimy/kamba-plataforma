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

from ...saida import PREFIXO_DE_LARGAR, PREFIXO_DE_RETOMAR_CARRINHO
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from ...validador.render import Oferta
from .apoio import Dependencias, _avisos_com, _botao_do_turno, _mensagens_deste_turno
from .arestas import (
    CARRINHO_GUARDADO,
    CARRINHO_LARGADO,
    CARRINHO_POR_ACTUALIZAR,
    CARRINHO_VAZIO,
    FALHA_DE_MOMENTO,
    LISTA_ANTIGA,
)
from .leitura import _CORTESIA, e_saudacao, sem_acento_minusculo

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

    `anterior` e o carrinho a que este sucede: com o id dele o COM muda o mesmo registo, e sem
    ele abre um novo, que substitui o que la estiver. Um turno repetido leva o id da primeira
    volta, que ja esta no *checkpoint*.
    """
    if deps.carrinhos_guardados is None:
        return {}
    no_estado = estado.get("cart") or {}
    origem = no_estado if no_estado.get("mudado_em") == estado["turn_id"] else anterior or {}
    guardado_id = origem.get("guardado_id")
    precos = carrinho.get("precos") or {}
    try:
        novo = await _chamar(
            deps,
            estado,
            "guardar",
            guardado_id=guardado_id,
            draft_id=carrinho["draft_id"],
            total_minor=carrinho["total_minor"],
            linhas=tuple((str(l["sku"]), int(l["qty"]), precos.get(l["sku"])) for l in carrinho["linhas"]),
        )
    except Exception:  # noqa: BLE001 — a porta ja o registou, e o carrinho da conversa continua
        novo = guardado_id
    return {} if novo is None else {"guardado_id": novo}


async def largar(deps: Dependencias, estado: Mapping[str, Any], guardado_id: str | None = None) -> bool:
    """Larga o guardado (o aberto, sem id). `False` tambem quando o COM nao respondeu.

    shortcut: um COM que falha duas vezes deixa o carrinho guardado, e o cliente que o largou
    ainda pode receber o lembrete, que leva o botao de o largar. Revê-se se o registo
    `drop-cart_por_responder` aparecer fora das instalacoes.
    """
    if deps.carrinhos_guardados is None:
        return False
    for _ in range(2):
        try:
            return bool(await _chamar(deps, estado, "largar", guardado_id=guardado_id))
        except Exception:  # noqa: BLE001 — a porta ja o registou
            continue
    return False


async def _trazer(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O guardado na forma do `cart`, **por revalidar**: sem `cart_id`, sem total que se cite.

    Levanta se o COM nao responder.
    """
    lido = await _chamar(deps, estado, "ler")
    if lido is None or not lido.linhas:
        return None
    try:
        for l in lido.linhas:
            Oferta(sku=l.sku, nome=l.nome, preco_tipo=l.preco_tipo)
    except ValueError:
        return None  # um nome que o *renderer* recusa prendia a resposta (KAM-032)
    return {
        "cart_id": "",
        "guardado_id": lido.guardado_id,
        "linhas": tuple({"sku": l.sku, "qty": l.qty} for l in lido.linhas),
        "ofertas": tuple({"sku": l.sku, "nome": l.nome, "preco_tipo": l.preco_tipo} for l in lido.linhas),
        "precos": {l.sku: l.preco_minor for l in lido.linhas if l.preco_minor is not None},
        "total_minor": lido.total_minor,
        "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
        "retomado_em": estado["turn_id"],
    }


def _retomado_neste_turno(estado: Mapping[str, Any]) -> bool:
    """Se este turno trouxe o carrinho, tambem quando se repete sobre o *checkpoint* dele."""
    carrinho = estado.get("cart") or {}
    origem = (carrinho.get("antes") or {}) if carrinho.get("mudado_em") == estado["turn_id"] else carrinho
    return origem.get("retomado_em") == estado["turn_id"]


def _tem_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se o da conversa ainda manda: o vivo, o que este turno mudou ou encomendou, e o que pode
    ter virado encomenda ha pouco."""
    from .linhas import carrinho_vivo

    carrinho = estado.get("cart") or {}
    return (
        carrinho_vivo(deps, estado) is not None
        or estado["turn_id"] in (carrinho.get("mudado_em"), carrinho.get("draft_gasto"))
        or (bool(carrinho.get("criacao_incerta")) and float(carrinho.get("expira_at", 0)) > deps.relogio())
    )


def _volta_ao_carrinho(estado: Mapping[str, Any]) -> bool:
    """Se o turno e so uma saudacao, um pedido do carrinho, ou o «Confirmar» de um ja vencido."""
    botao = _botao_do_turno(estado)
    if botao:
        orcamento = (estado.get("orcamento_oferecido") or {}).get("oferta")
        return botao.startswith(PREFIXO_DE_CONFIRMACAO) and botao != f"{PREFIXO_DE_CONFIRMACAO}{orcamento}"
    if estado.get("input_kind") not in ("text", "audio"):
        return False
    textos = _mensagens_deste_turno(estado)
    chamam = [e_saudacao(t) or pede_o_carrinho(t) for t in textos]
    # Quem saudou e pediu outra coisa no mesmo lote quer a outra coisa.
    return any(chamam) and all(
        c or _CORTESIA.match(sem_acento_minusculo(t)) for c, t in zip(chamam, textos, strict=True)
    )


async def retomar_no_classify(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `classify` de um turno que traz o carrinho de volta, ou `None`.

    Os toques `cart:*` nao passam por aqui: ja vao ao `cart_build`, que os resolve. Com o modelo
    em baixo a frase vai ao menu, como todas. **Se o COM nao responde, o turno segue como se nao
    houvesse carrinho**: uma saudacao tem resposta sem ele.
    """
    if deps.carrinhos_guardados is None or estado.get("degradado"):
        return None
    if _retomado_neste_turno(estado):
        return {"intent": "comprar"}
    if not _volta_ao_carrinho(estado) or _tem_carrinho(deps, estado):
        return None
    try:
        guardado = await _trazer(deps, estado)
    except Exception:  # noqa: BLE001 — a porta ja o registou
        return None
    if guardado is None:
        return None
    return {"intent": "comprar", "cart": guardado, "stage": "awaiting_confirm"}


async def tratar_o_guardado(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `cart_build` quando o turno e sobre o carrinho guardado, ou `None`."""
    if deps.carrinhos_guardados is None:
        return None
    if _retomado_neste_turno(estado):
        return await _mostrar(deps, estado)
    botao = _botao_do_turno(estado)
    lembrete = botao_do_lembrete(botao)
    if lembrete is not None and lembrete[0] == PREFIXO_DE_LARGAR:
        return await _largar_pelo_lembrete(deps, estado, lembrete[1])

    from .linhas import mostrar_outra_vez, toque_do_carrinho

    if lembrete is None and toque_do_carrinho(botao) is None:
        return None
    if _tem_carrinho(deps, estado):
        # Os toques do carrinho a vista sao os de sempre; o do lembrete mostra-o.
        return None if lembrete is None else await mostrar_outra_vez(deps, estado)
    try:
        guardado = await _trazer(deps, estado)
    except Exception:  # noqa: BLE001 — a porta ja o registou
        return {"avisos": _avisos_com(estado, FALHA_DE_MOMENTO)}
    if guardado is None:
        return None if lembrete is None else {"avisos": _avisos_com(estado, CARRINHO_VAZIO)}
    return await _mostrar(deps, dict(estado, cart=guardado))


async def _mostrar(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    from .linhas import mostrar_outra_vez

    delta = await mostrar_outra_vez(deps, estado, CARRINHO_GUARDADO)
    if CARRINHO_POR_ACTUALIZAR not in delta["avisos"]:
        return delta
    # O COM caiu entre as duas chamadas. O carrinho por revalidar nao fica na conversa: continua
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
    """«Largar carrinho»: larga **o do lembrete**, e nunca um que o cliente fez depois."""
    from .linhas import carrinho_vivo, mostrar_outra_vez

    vivo = carrinho_vivo(deps, estado)
    e_o_da_conversa = (estado.get("cart") or {}).get("guardado_id") == guardado_id
    largado = False
    try:
        largado = bool(await _chamar(deps, estado, "largar", guardado_id=guardado_id))
    except Exception:  # noqa: BLE001 — a porta ja o registou
        if not e_o_da_conversa or vivo is None:
            return {"avisos": _avisos_com(estado, FALHA_DE_MOMENTO)}
    if vivo is not None and not e_o_da_conversa:
        return await mostrar_outra_vez(deps, estado, LISTA_ANTIGA)
    if vivo is not None or largado:
        return {
            "avisos": _avisos_com(estado, CARRINHO_LARGADO),
            "cart": None,
            "stage": "browsing",
            "ultima_oferta": None,
        }
    return {"avisos": _avisos_com(estado, CARRINHO_VAZIO)}
