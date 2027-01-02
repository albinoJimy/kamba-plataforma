"""O menu de entrada, e a retoma do que o cliente deixou a meio (KAM-383).

So com a `KAMBA_MENU_DE_ENTRADA`. **Quem abre a porta e a saudacao**: «ola», «bom dia», sozinhos.
Uma frase com um produto nunca passa por aqui, seja a primeira da conversa ou a decima (R-040).

Uma saudacao le o que ficou a meio, com prazo, e responde uma de duas coisas:

```text
ha um pedido por pagar, ou um carrinho    a retoma, em botoes, e o «Ver o menu»
nao ha nada, ou nao se conseguiu ler      o menu das cinco opcoes, em lista
```

Com a ajuda na pesquisa, o menu leva a frente o «Ver os produtos» (KAM-670), se a loja tem categorias com
artigos por vender. Le-se ao mesmo tempo e com o mesmo prazo: sem resposta, sai o menu das cinco.

**Em que ponto esta o pagamento di-lo o COM, cobranca a cobranca** (KAM-403), e nao a
`platform.estado_da_venda` (KAM-416): essa fala da ultima coisa que o cliente fez, e quem disse
«ja paguei» e a seguir pesquisou outro artigo le-se la como quem pesquisa. Sem a situacao da
cobranca, o pedido nao se oferece. O que a funcao da base diz de quem voltou so se regista (KAM-445), no
fim do turno, em `tls/estado_da_venda.py`: aqui ninguem espera por ela.

**Nada aqui cria, cancela ou paga**: os toques vao aos nos que ja os servem, que voltam a ler tudo.
"""

from __future__ import annotations

import asyncio
import datetime
import re
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from ...escolhas import Aberta, Opcao, frase_limpa, traduzir
from ...pagamento_por_concluir import EM_PROCESSAMENTO, TEXTOS_NA_CONSULTA, botoes
from ...saida import (
    OPCAO_COMPRAR,
    OPCAO_O_QUE_VENDE,
    OPCAO_PROCURAR,
    OPCAO_VER_O_MENU,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_PAGO,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DE_RETOMAR_CARRINHO,
    PREFIXO_DE_TENTAR,
    PREFIXO_DO_RESTO,
    titulo_do_botao,
)
from ...validador.normalizacao import kz_display
from .ajuda import categorias_a_venda
from .apoio import Dependencias, _botao_do_turno, _mensagens_deste_turno, registar_entrada, resposta_anterior
from .degradado.textos import OPCAO_HUMANO, OPCAO_LOJA, OPCAO_PEDIDO
from .encomendas import POR_PAGAR, ler_as_abertas, prazo_terminado
from .guardado import ler_o_guardado, por_verificar, resposta_ao_lembrete
from .leitura import _CORTESIA, e_saudacao, pede_o_menu, pergunta_por_quem_responde, sem_acento_minusculo
from .linhas import carrinho_vivo
from .perguntas import PERGUNTAS
from .passos import artigo_em_conversa
from .ponto_da_compra import POR_PAGAR as POR_PAGAR_, SEM_CARRINHO, ponto_da_compra
from .textos import (
    BOTAO_HUMANO,
    MSG_FORA_DE_AMBITO,
    TEXTOS_DA_AJUDA,
    TEXTOS_DA_ENTRADA,
    TEXTOS_DAS_ESCOLHAS,
    TEXTOS_DO_CARRINHO,
)

#: Quanto a primeira resposta espera pelo que ficou a meio, com as duas leituras ao mesmo tempo.
#: *Proposta*, abaixo do tecto de cada uma no COM (2 s): passado ele, o cliente recebe o menu.
PRAZO_DA_RETOMA_S: Final = 1.5

#: As que so existem neste menu. As outras duas, e o colega, sao as do modo degradado.
SO_DO_MENU: Final = (OPCAO_O_QUE_VENDE, OPCAO_COMPRAR, OPCAO_PROCURAR, OPCAO_VER_O_MENU)

#: As cinco opcoes, com o detalhe que a linha da lista mostra.
_DO_MENU: Final = (
    (OPCAO_COMPRAR, "detalhe_comprar"),
    (OPCAO_PROCURAR, "detalhe_procurar"),
    (OPCAO_PEDIDO, "detalhe_pedido"),
    (OPCAO_LOJA, "detalhe_loja"),
    (OPCAO_HUMANO, "detalhe_humano"),
)

#: Os botoes da retoma que sao do pedido por pagar.
_DO_PEDIDO: Final = (PREFIXO_DE_RETOMAR, PREFIXO_DE_TENTAR, PREFIXO_DO_RESTO, PREFIXO_DE_PAGO)
_QUER_PAGAR: Final = re.compile(
    r"^(?:(?:sim|ok|quero|queria|vou|posso|como|eu) )*(?:pagar|(?<=como )pago|(?<=como eu )pago)"
    r"(?: (?:o|a|agora|ja|meu|minha|esse|essa|pedido|encomenda|por favor))*$"
)

_FALHOU: Final = object()


@dataclass(frozen=True, slots=True)
class Resposta:
    texto: str
    botoes: tuple[dict[str, str], ...] = ()
    lista: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class _Parte:
    """O que ha a retomar de um dos lados: as linhas do texto e os botoes, por ordem."""

    linhas: tuple[str, ...]
    ids: tuple[str, ...]


def so_saudou(estado: Mapping[str, Any]) -> bool:
    """Se tudo o que o cliente escreveu neste turno e uma saudacao, com ou sem cortesia."""
    if _botao_do_turno(estado) or estado.get("input_kind") not in ("text", "audio"):
        return False
    textos = _mensagens_deste_turno(estado)
    saudam = [e_saudacao(t) for t in textos]
    return any(saudam) and all(
        s or _CORTESIA.match(sem_acento_minusculo(t)) for s, t in zip(saudam, textos, strict=True)
    )


async def responder(
    deps: Dependencias, estado: Mapping[str, Any], *, primeiro_turno: bool
) -> Resposta | None:
    """A resposta a uma saudacao ou a uma opcao so do menu, ou `None` se o turno nao e nenhuma."""
    if not deps.menu_de_entrada or estado.get("intent") != "outro":
        return None
    botao = _botao_do_turno(estado)
    if botao == OPCAO_COMPRAR:
        return Resposta(TEXTOS_DA_ENTRADA["comprar"])
    if botao == OPCAO_PROCURAR:
        # KAM-387: a dica promete a referencia, que so se procura com a mesma flag.
        if deps.ajuda_na_pesquisa:
            return Resposta(TEXTOS_DA_AJUDA["procurar_com_dica"])
        return Resposta(TEXTOS_DA_ENTRADA["procurar"])
    if botao in (OPCAO_VER_O_MENU, OPCAO_O_QUE_VENDE):  # o segundo so chega aqui com a ajuda desligada
        return _menu(vende=await _ha_o_que_ver(deps, estado))
    if (sobre := pergunta_pelo_assistente(deps, estado)) is not None:
        if ponto_da_compra(deps, estado) not in (SEM_CARRINHO, POR_PAGAR_):
            # A meio da compra o menu tapava a lista: so as duas saidas, e «o segundo» continua a ser dela.
            return Resposta(TEXTOS_DA_ENTRADA[f"{sobre}_a_meio" if sobre == "sou_automatico" else sobre])
        return _menu(TEXTOS_DA_ENTRADA[sobre] + "\n", vende=await _ha_o_que_ver(deps, estado))
    if not so_saudou(estado):
        return None
    registar_entrada(deps, estado, "saudacao")
    ola = TEXTOS_DA_ENTRADA["ola" if primeiro_turno else "ola_de_volta"]
    # Ao mesmo tempo, mas a retoma nao leva a linha dos produtos, e nao espera por ela.
    vende = asyncio.create_task(_ha_o_que_ver(deps, estado))
    try:
        return await _retoma(deps, estado, ola) or _menu(ola, vende=await vende)
    finally:
        vende.cancel()


def pergunta_pelo_assistente(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """KAM-672. `o_que_faco` ou `sou_automatico`, quando a mensagem inteira pergunta por quem responde."""
    if not deps.menu_de_entrada or _botao_do_turno(estado) or estado.get("input_kind") not in ("text", "audio"):
        return None
    ditas = [
        d for t in _mensagens_deste_turno(estado) for d in t.split("\n")
        if not e_saudacao(d) and not _CORTESIA.match(sem_acento_minusculo(d))
    ]
    lidas = [pergunta_por_quem_responde(d, com_artigo=artigo_em_conversa(deps, estado)) for d in ditas]
    return None if not lidas or None in lidas else lidas[-1]


def outra_vez_por_perceber(deps: Dependencias, estado: Mapping[str, Any], *, com_opcoes: bool = False) -> str | None:
    """KAM-672. O texto da segunda e da terceira mensagem seguida que nao se percebe, ou `None` na primeira.

    A conta e a ultima resposta que demos, que ja vive na janela da conversa: qualquer outra volta ao principio.
    """
    if not (deps.menu_de_entrada and deps.estado_da_conversa):
        return None
    ultima = resposta_anterior(estado)
    primeiras = (MSG_FORA_DE_AMBITO, TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"], TEXTOS_DAS_ESCOLHAS["o_que_quer"])
    segundas = (TEXTOS_DA_ENTRADA["por_exemplo"], TEXTOS_DA_ENTRADA["por_exemplo_com_opcoes"])
    if ultima.endswith((*segundas, TEXTOS_DA_ENTRADA["continuo_sem_perceber"])):
        return TEXTOS_DA_ENTRADA["continuo_sem_perceber"]
    return segundas[com_opcoes] if ultima.endswith(primeiras) else None


def o_que_a_resposta_escolhe(texto: str, aberta: Aberta | None) -> tuple[Opcao, ...]:
    """O que uma resposta escrita quer dizer, com a retoma no ecra: uma opcao, as que ficam em duvida, ou nada.

    So o que as regras do KAM-458 nao leem no rotulo: «quero pagar», «sim», «não quero», «menu».
    """
    dito = frase_limpa(texto)
    if pede_o_menu(texto):
        return (_opcao(OPCAO_VER_O_MENU),)
    opcoes = () if aberta is None else aberta.opcoes
    if not any(o.id == OPCAO_VER_O_MENU for o in opcoes):
        return ()
    do_pedido = tuple(o for o in opcoes if o.id.startswith(_DO_PEDIDO))
    do_carrinho = tuple(o for o in opcoes if o.id.startswith(PREFIXO_DE_RETOMAR_CARRINHO))
    if _QUER_PAGAR.match(dito):
        return do_pedido
    resposta = resposta_ao_lembrete(texto)
    if resposta is None:
        return ()
    if do_carrinho and not do_pedido:
        return (_opcao(resposta + do_carrinho[0].id.removeprefix(PREFIXO_DE_RETOMAR_CARRINHO)),)
    if resposta == PREFIXO_DE_RETOMAR_CARRINHO:
        return tuple(o for o in opcoes if o.id not in (OPCAO_VER_O_MENU, BOTAO_HUMANO)) if do_pedido else ()
    # «não quero» com as duas coisas: nao se adivinha qual. So com o pedido, segue o «cancelar».
    return do_pedido + do_carrinho if do_carrinho else ()


def _opcao(ident: str) -> Opcao:
    return Opcao(ident, titulo_do_botao(ident))


async def _ha_o_que_ver(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se o menu leva a linha dos produtos: a loja tem categorias, e leram-se a tempo (KAM-670)."""
    if not deps.ajuda_na_pesquisa:
        return False
    lidas = await _no_prazo(deps, estado, "categorias", categorias_a_venda(deps, estado))
    return lidas is not _FALHOU and bool(lidas)


def _menu(ola: str = "", *, vende: bool = False) -> Resposta:
    linhas = (((OPCAO_O_QUE_VENDE, "detalhe_vende"),) if vende else ()) + _DO_MENU
    opcoes = tuple(Opcao(i, titulo_do_botao(i), TEXTOS_DA_ENTRADA[d]) for i, d in linhas)
    _, lista = traduzir(PERGUNTAS["menu"], opcoes)
    junta = "" if ola.endswith("\n") else " "
    return Resposta(f"{ola}{junta}{TEXTOS_DA_ENTRADA['menu']}".strip(), lista=lista)


async def _retoma(deps: Dependencias, estado: Mapping[str, Any], ola: str) -> Resposta | None:
    pedido, carrinho = await asyncio.gather(_por_pagar(deps, estado), _carrinho(deps, estado))
    if pedido is None and carrinho is None:
        return None
    # O que esta por pagar tem prazo, e vem primeiro. Com os dois, o carrinho toma o lugar do
    # colega, que continua no menu.
    if carrinho is None:
        ids = (*pedido.ids, OPCAO_VER_O_MENU, BOTAO_HUMANO)[:3]
    elif pedido is None:
        ids = (*carrinho.ids, OPCAO_VER_O_MENU, BOTAO_HUMANO)
    else:
        ids = (pedido.ids[0], *carrinho.ids, OPCAO_VER_O_MENU)
    linhas = [ola]
    for parte in (pedido, carrinho):
        linhas.extend(parte.linhas if parte is not None else ())
    linhas.append(TEXTOS_DA_ENTRADA["o_que_fazer_agora"])
    tocaveis, _ = traduzir(PERGUNTAS["retoma"], tuple(Opcao(i, titulo_do_botao(i)) for i in ids))
    return Resposta("\n".join(linhas), botoes=tocaveis)


async def _no_prazo(
    deps: Dependencias, estado: Mapping[str, Any], oque: str, leitura: Awaitable[Any]
) -> Any:
    """O que a leitura deu, ou `_FALHOU`. **Nunca levanta**: a saudacao tem resposta sem ela."""
    try:
        return await asyncio.wait_for(leitura, PRAZO_DA_RETOMA_S)
    except TimeoutError:
        registar_entrada(deps, estado, f"{oque}_por_prazo")
    except Exception:  # noqa: BLE001 — o COM ou a base em baixo, ou uma resposta fora da forma
        registar_entrada(deps, estado, f"{oque}_upstream")
    return _FALHOU


async def _por_pagar(deps: Dependencias, estado: Mapping[str, Any]) -> _Parte | None:
    """O pedido por pagar mais recente, se ainda ha pagamento a fazer por ele."""
    if deps.encomendas_abertas is None:
        return None
    lidas = await _no_prazo(deps, estado, "pedido", ler_as_abertas(deps, estado))
    if lidas is _FALHOU:
        return None
    agora = datetime.datetime.fromtimestamp(deps.relogio(), datetime.UTC)
    # So os que se sabe que estao por pagar: pedir o pagamento a quem ja disse que pagou, ou sem se
    # saber, era pedir que pague duas vezes. Os outros continuam em «O meu pedido».
    por_pagar = [
        e
        for e in lidas
        if e.estado == POR_PAGAR
        and e.entrega is None  # KAM-408: em numerario paga-se a porta, e pode ja estar pago
        and not prazo_terminado(e)
        and e.pagamento is not None
        and (e.pagamento.situacao == EM_PROCESSAMENTO or e.pagamento.por_tentar(agora))
    ]
    if not por_pagar:
        return None
    pedido, *outros = por_pagar
    pagamento = pedido.pagamento
    if pagamento.por_tentar(agora):
        # KAM-403: a loja recusou, recebeu uma parte, ou nao respondeu. A frase e os botoes sao os
        # da consulta, que diz a quem pode ja ter pago que nao pague outra vez.
        linhas = (
            TEXTOS_DA_ENTRADA["sobre_o_pedido"].format(numero=pedido.numero_publico),
            TEXTOS_NA_CONSULTA[pagamento.situacao],
        )
        ids = botoes(pagamento, pedido.numero_publico, outro_meio=False)
    else:
        qual = "por_pagar" if pedido.total_minor is not None else "por_pagar_sem_total"
        total = "" if pedido.total_minor is None else kz_display(pedido.total_minor)
        linhas = (TEXTOS_DA_ENTRADA[qual].format(numero=pedido.numero_publico, total=total),)
        ids = (f"{PREFIXO_DE_RETOMAR}{pedido.numero_publico}",)
    if outros and deps.consulta_da_encomenda:
        linhas += (TEXTOS_DA_ENTRADA["outros_por_pagar"],)
    return _Parte(linhas, ids)


async def _carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> _Parte | None:
    """O carrinho desta conversa, ou o que ficou guardado de outra."""
    if not deps.varias_linhas or por_verificar(deps, estado):
        return None
    vivo = carrinho_vivo(deps, estado)
    if vivo is not None:
        return _Parte((_quantos(vivo),), (f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}",))
    if deps.carrinhos_guardados is None:
        return None
    guardado = await _no_prazo(deps, estado, "carrinho", ler_o_guardado(deps, estado))
    if guardado is _FALHOU or guardado is None:
        return None
    linhas = (_quantos(guardado),)
    if guardado["faltam_artigos"]:
        registar_entrada(deps, estado, "linha_retirada")
        linhas += (TEXTOS_DO_CARRINHO["fora_da_loja"],)
    return _Parte(linhas, (f"{PREFIXO_DE_RETOMAR_CARRINHO}{guardado['guardado_id']}",))


def _quantos(carrinho: Mapping[str, Any]) -> str:
    quantos = len(carrinho["linhas"])
    if quantos == 1:
        return TEXTOS_DA_ENTRADA["carrinho_de_um"]
    return TEXTOS_DA_ENTRADA["carrinho"].format(quantos=quantos)


__all__ = ["PRAZO_DA_RETOMA_S", "SO_DO_MENU", "Resposta", "o_que_a_resposta_escolhe", "outra_vez_por_perceber", "pergunta_pelo_assistente", "responder", "so_saudou"]
