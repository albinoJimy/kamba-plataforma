"""O pedido de orcamento e o «Aceito» a uma proposta da loja (`quote_request`)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any, Final

from ...orcamento.regras import referencia_do_aceito
from ...saida import PREFIXO_DE_DETALHES, PREFIXO_DO_ACEITO
from ...tls.contexto import Confirmation
from .apoio import (
    Dependencias,
    MOTIVO_ORCAMENTO_ACEITE,
    _avisos_com,
    _botao_do_turno,
    _com_retry,
    _invocar,
    chave_do_turno,
    com_codigos,
)
from .arestas import ORCAMENTO_EM_CURSO, ORCAMENTO_FECHADO, ORCAMENTO_INDISPONIVEL, ORCAMENTO_PEDIDO
from .ficha import tocou_em
from .leitura import _texto_a_tratar
from .quantidade import ler_quantidade

#: O «aceito» de uma proposta de orcamento (KAM-220), por palavras. Curto de
#: proposito: e so a forma da aceitacao, e e o ultimo pedido do cliente na base
#: que decide se ha alguma coisa para aceitar. A negacao («nao aceito») nao e
#: aceitacao — e cai no fluxo normal.
_ACEITO: Final = re.compile(r"\b(?:aceito|aceitamos|aceite|esta aceite)\b")
_NAO_ACEITO: Final = re.compile(r"\bnao\s+(?:\w+\s+)?aceit")

#: O botao «Aceito» de uma proposta, `aceitar_orcamento:ORC-…`. A proposta de
#: texto leva-o desde o KAM-226 (`_notificar` do `tls/orcamento.py`), com a
#: referencia **daquela** proposta (decisao do fundador de 2026-11-20, opcao B);
#: o *template* da janela fechada nao leva botoes. O grafo reconhece-o pela
#: razao do `menu:*` do KAM-037: um identificador nosso decide antes do texto.
#: A forma e a do `regras.botao_aceitar`, que e quem o poe na proposta.
PREFIXO_DO_ACEITO_ORCAMENTO: Final = PREFIXO_DO_ACEITO


def pediu_para_aceitar(texto: str, botao: str = "") -> bool:
    """Se o cliente aceitou uma proposta, pelo botao ou por palavras."""
    if referencia_do_aceito(botao) is not None:
        return True
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(texto.lower())
    return bool(_ACEITO.search(normalizado)) and not _NAO_ACEITO.search(normalizado)


#: O cliente pede uma conta, um desconto ou um total (KAM-220, criterio 2).
#: **O bot nunca a faz**: a frase vai ao `retrieve` como pergunta de preco, e um
#: `sob_consulta` volta com a oferta de pedir o orcamento ao dono. Sem acentos:
#: compara-se o texto normalizado.
_PEDE_CONTA: Final = re.compile(
    r"\b(?:calcul\w*|faz(?:er|es|e)? a conta|desconto\w*|abatimento|por ?cento|"
    r"percent\w*|mais barato|quanto (?:fica|sai|faz|da)|total|preco para)\b|%"
)


def pediu_uma_conta(texto: str) -> bool:
    """Se o cliente pediu uma conta, um desconto ou um total, por palavras."""
    from ...validador.normalizacao import sem_acento

    return bool(_PEDE_CONTA.search(sem_acento(texto.lower())))


async def _ler_o_ultimo(deps: "Dependencias", estado: Mapping[str, Any]) -> Any:
    """O ultimo pedido do cliente, ou `None` — tambem se a porta falhar.

    **Uma leitura que falha nao rebenta o turno** (achado 3 da revisao): o
    «aceito» e a conta caem no fluxo normal, que e o que acontece sem porta.
    So se le com o modulo activo: sem ele, o tenant nao tem pedidos.
    """
    porta = deps.orcamentos
    ler = getattr(porta, "ultimo_pedido", None)
    if ler is None:
        return None
    try:
        if not await _modulo_activo(deps, estado):
            return None
        return await ler(estado["tenant_id"], estado["contact_id"])
    except Exception:  # noqa: BLE001 — a base em baixo nao rebenta o turno
        return None


async def _modulo_activo(deps: "Dependencias", estado: Mapping[str, Any]) -> bool:
    """O modulo `orcamento` do tenant, pela porta. Sem a pergunta, `False`."""
    activo = getattr(deps.orcamentos, "activo", None)
    if activo is None:
        return False
    return bool(await activo(estado["tenant_id"]))


async def _ultimo_sob_consulta(deps: "Dependencias", estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O `sku` do ultimo pedido de orcamento do cliente, para uma conta sem produto."""
    ultimo = await _ler_o_ultimo(deps, estado)
    if ultimo is None:
        return None
    return {"referencia": ultimo.referencia, "estado": ultimo.estado, "sku": ultimo.sku}


async def _ler_pela_referencia(
    deps: "Dependencias", estado: Mapping[str, Any], referencia: str
) -> tuple[bool, Any]:
    """`(lido, pedido)`: o pedido deste cliente com a referencia do botao (KAM-226).

    `lido` falso e a porta sem a leitura, o modulo inactivo ou a base em baixo:
    o turno segue o fluxo normal, como no `_ler_o_ultimo`. `lido` verdadeiro com
    `None` e uma referencia que nao e de nenhum pedido **deste** cliente.
    """
    ler = getattr(deps.orcamentos, "pedido_por_referencia", None)
    if ler is None:
        return False, None
    try:
        if not await _modulo_activo(deps, estado):
            return False, None
        return True, await ler(estado["tenant_id"], estado["contact_id"], referencia)
    except Exception:  # noqa: BLE001 — a base em baixo nao rebenta o turno
        return False, None


async def _decidir_o_aceito(
    deps: "Dependencias", estado: Mapping[str, Any], referencia: str | None = None
) -> dict[str, Any] | None:
    """O delta do `classify` para um «aceito», ou `None` se nao houver o que aceitar.

    **Nenhum caminho daqui cria um pedido** (criterio 9 do KAM-123). Sem porta,
    ou sem pedido nenhum deste cliente, o turno segue o fluxo normal.

    **Com a `referencia` do botao** (KAM-226, decisao do fundador de 2026-11-20,
    opcao B), decide o pedido **daquela** proposta e daquele cliente, e nao o
    ultimo: o botao de uma proposta vencida diz que ja nao esta valida, mesmo
    com um pedido mais novo; o de uma valida aceita-a, mesmo com um mais novo
    em curso. Uma referencia que nao e deste cliente tambem ja nao vale. A
    palavra escrita continua a decidir pelo ultimo pedido.
    """
    porta = deps.orcamentos
    if referencia is not None:
        lido, ultimo = await _ler_pela_referencia(deps, estado, referencia)
        if not lido:
            return None
        if ultimo is None:
            return {"intent": "outro", "avisos": _avisos_com(estado, ORCAMENTO_FECHADO)}
    else:
        ultimo = await _ler_o_ultimo(deps, estado)
        if ultimo is None:
            return None
    agora = porta.agora()
    contexto = {"referencia": ultimo.referencia, "estado": ultimo.estado}
    if ultimo.aceitavel(agora):
        return {
            "intent": "humano",
            "handoff_motivo": MOTIVO_ORCAMENTO_ACEITE,
            "orcamento": contexto,
        }
    aviso = ORCAMENTO_FECHADO if ultimo.fechado(agora) else ORCAMENTO_EM_CURSO
    return {"intent": "outro", "avisos": _avisos_com(estado, aviso), "orcamento": contexto}


def quote_request(deps: Dependencias):
    """Arestas 46 e 47 (KAM-220): o `request_quote`, com o botao que o cliente tocou.

    **O botao do turno, e nao um reconstruido do `sku`**, pela razao do
    `create_order`: reconstrui-lo fazia o passo 4 comparar o `sku` consigo
    mesmo. O pedido e idempotente na base (dez minutos, por contacto e `sku`), e
    por isso um segundo toque devolve o mesmo pedido e a mesma frase.

    **Nenhum caminho daqui diz um valor**: o aviso e o de «pedi ao dono», ou o de
    «nao consegui», e o preco chega numa proposta a parte.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        oferecido = dict(estado.get("orcamento_oferecido") or {})
        tocado = _botao_do_turno(estado)
        confirmacao = Confirmation(
            botao=tocado,
            contact_id=estado["contact_id"],
            turn_id=estado["turn_id"],
        )
        argumentos: dict[str, Any] = {
            "oferta": str(oferecido.get("oferta") or ""),
            "sku": str(oferecido.get("sku") or ""),
        }
        if oferecido.get("quantidade") is not None:
            argumentos["quantidade"] = oferecido["quantidade"]
        resultado = await _com_retry(
            lambda: _invocar(
                deps,
                estado,
                "request_quote",
                argumentos,
                confirmacao=confirmacao,
                chave=chave_do_turno(estado),
            )
        )
        aviso = ORCAMENTO_PEDIDO if resultado.ok else ORCAMENTO_INDISPONIVEL
        return {"avisos": _avisos_com(estado, aviso)}

    return no


def _oferta_de_orcamento(
    deps: Dependencias,
    estado: Mapping[str, Any],
    ofertas: tuple[Any, ...],
    blocos: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """O orcamento a oferecer neste turno, ou `None` (KAM-220, criterio 2).

    **Um** por turno, o do primeiro `sob_consulta` das ofertas, e so numa
    pergunta de produto ou de preco: o botao e o consentimento para gastar um
    `orcamentos_mes` (opcao C do fundador, 2026-11-19), e mais de um botao
    `confirm:*` na mesma mensagem era pedir ao cliente que adivinhasse qual.
    Nada se oferece se o turno ja leva botoes (o carrinho) ou se a vertical nao
    tem o `request_quote` na lista de permitidas.
    """
    if "request_quote" not in tuple(deps.tools_permitidas):
        return None
    if estado.get("intent") not in ("produto", "preco_stock"):
        return None
    if any(b.get("type") == "buttons" for b in blocos):
        return None
    for oferta in ofertas:
        if oferta.get("preco_tipo") == "sob_consulta":
            sku = str(oferta["sku"])
            anterior = estado.get("orcamento_oferecido")
            if (
                tocou_em(estado, PREFIXO_DE_DETALHES)
                and isinstance(anterior, Mapping)
                and anterior.get("sku") == sku
                and float(anterior.get("expira_at") or 0) > deps.relogio()
            ):
                # KAM-388: ler os detalhes nao gasta o botao que ainda esta no ecra.
                return dict(anterior)
            return {
                "oferta": _id_da_oferta(estado, sku),
                "sku": sku,
                # Sem a omissao de uma: e informacao para o dono, e uma inventada era pior
                # do que nenhuma.
                "quantidade": ler_quantidade(
                    com_codigos(deps, _texto_a_tratar(estado)), str(oferta.get("nome") or "")
                ).valor,
                "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
            }
    return None


def _id_da_oferta(estado: Mapping[str, Any], sku: str) -> str:
    """O identificador opaco que o botao cita: um por oferta (`thread`, turno, `sku`).

    Opaco, como o `cart_id`: **nao** e o `sku`, porque a chave do passo 5 deriva
    dele, e com o `sku` um segundo pedido do mesmo artigo nos trinta dias da
    retencao devolvia o primeiro (achado 1 da revisao adversarial).

    **Consoantes coladas ao `orc_`, e nao hexadecimal depois de `orc-`**
    (KAM-234). Medido em duzentas mil: o hexadecimal saia mudado do
    `texto_seguro` uma vez em ~600 — uma corrida de treze ou mais digitos que
    passa o Luhn, ou a forma de um IBAN com o *mod 97* certo. O processo
    entrega o toque no `botao`, que a guarda nao redige; mas um toque lido da
    janela (a segunda leitura do `_botao_do_turno`) chegava como
    `confirm:orc-…[cartao removido]` e dava `STALE_CONFIRMATION`.
    Sem digitos nao casa o PAN, o IBAN nem o BI. **E sem o hifen**, porque ele
    abria uma fronteira de palavra antes das letras: com `orc-` e consoantes, o
    prefixo `lgbt` do lexico sensivel casava uma vez em ~28 mil. O `_` conta
    como letra, e a unica fronteira que sobra e antes do `orc`. Os mesmos
    noventa e seis bits.
    """
    cru = f"{estado.get('thread_id')}:{int(estado.get('turn_seq') or 0)}:{sku}"
    return "orc_" + hashlib.sha256(cru.encode()).hexdigest()[:24].translate(_CONSOANTES_DA_OFERTA)


#: Dezasseis consoantes para os dezasseis valores de um hexadecimal (KAM-234).
_CONSOANTES_DA_OFERTA: Final = str.maketrans("0123456789abcdef", "bcdfghjklmnpqrst")


async def _modulo_activo_ou_nao(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se se pode oferecer o botao: o modulo `orcamento` do tenant, e falha fechada."""
    try:
        return await _modulo_activo(deps, estado)
    except Exception:  # noqa: BLE001 — sem a resposta, nao se oferece
        return False
