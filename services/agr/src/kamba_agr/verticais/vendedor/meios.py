"""O meio de pagamento: escolhe-lo ao confirmar, e muda-lo enquanto nao se pagou (KAM-400).

```text
«Confirmar», com um meio     -> cria a encomenda com ele (o resumo ja o disse)
«Confirmar», com mais        -> «Como quer pagar?»  -> meio:{meio}:{cart_id}  -> cria
                                                       outro toque na mesma pergunta -> muda
«Mudar pagamento» num pedido -> forma:{numero}      -> forma:{meio}:{numero}  -> muda
```

Quem sabe que meios ha e o COM, em cada chamada: aqui nao se guarda nenhuma regra. Mudar nao cria
cobranca: grava a escolha, e o servico de pagamentos troca a cobranca pelo evento.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any, Final

from ...escolhas import Aberta, Opcao, diz_uma_posicao, frase_limpa, traduzir
from ...meios_da_encomenda import MeioPorMudar, MeiosDaEncomenda
from ...saida import (
    OPCAO_VER_O_MENU,
    PREFIXO_DE_ABRIR,
    PREFIXO_DA_FORMA,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DO_MEIO,
    meio_e_referencia,
    titulo_do_botao,
)
from ...tls.meios import LOJA_SEM_MEIOS, MEIO_INACTIVO, POR_ACEITAR
from .apoio import Dependencias, _botao_do_turno, _resposta_estatica
from .perguntas import PERGUNTAS
from .textos import BOTAO_HUMANO, MEIO_POR_EXTENSO, TEXTOS_DOS_MEIOS

#: Os meios sem dados de pagamento por enviar.
_NUMERARIO: Final = ("numerario_loja", "numerario_entrega")

#: O cliente escreveu o meio em vez de tocar nele: **so** o meio, e o que se poe a volta dele. Uma
#: frase com mais alguma coisa e outro assunto («transferencia feita», «qual e o iban?»).
_DIZ_UM_MEIO: Final = re.compile(
    r"(?:(?:ola|ok|sim|entao|afinal|eu|quero|queria|prefiro|escolho|vou|posso|pode ser|fico com|"
    r"pagar|pago|pagamento|forma de pagamento|por|com|em|via|de|a|o|no|na|pelo) )*"
    r"(?:transferencia(?: bancaria)?|transferir|multicaixa(?: express)?|express|numerario|dinheiro|cash)"
    r"(?: (?:na loja|na entrega|por favor|pf|se faz favor|obrigad[oa]))*"
)


def toque_no_meio(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[str, str] | None:
    """`(meio, cart_id)` de um toque na pergunta do carrinho, ou `None`."""
    return meio_e_referencia(PREFIXO_DO_MEIO, _botao_do_turno(estado)) if deps.meios else None


def meios_do_carrinho(deps: Dependencias, carrinho: Any) -> tuple[str, ...] | None:
    """Os meios que o COM deu com a proposta; `None` se a escolha nao existe."""
    if not deps.meios or not isinstance(carrinho, Mapping) or "meios" not in carrinho:
        return None
    return tuple(carrinho["meios"])


def encomenda_do_toque(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """A encomenda que o carrinho deste toque ja criou **noutro** turno, ou `None`.

    O botao do outro meio fica no ecra: tocar nele depois de o pedido existir e mudar de ideias,
    e nao um segundo pedido. O mesmo turno, repetido, segue para o `create_order`.
    """
    tocado = toque_no_meio(deps, estado)
    carrinho = estado.get("cart")
    if (
        tocado is None
        or not isinstance(carrinho, Mapping)
        or carrinho.get("cart_id") != tocado[1]
        or carrinho.get("draft_gasto") in (None, estado["turn_id"])
    ):
        return None
    return carrinho.get("encomenda_id") or None


def escreveu_um_meio(
    deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None, texto: str
) -> bool:
    """Se respondeu por escrito a «como quer pagar?». Mostra-se outra vez: so o toque escolhe.

    As opcoes ficam no ecra depois de respondidas. Com o carrinho ja encomendado, a pergunta dele
    acabou, e «transferencia» e conversa sobre o pedido.
    """
    if not deps.meios or aberta is None:
        return False
    carrinho = estado.get("cart")
    por_escolher = isinstance(carrinho, Mapping) and not carrinho.get("draft_gasto")
    prefixos = (PREFIXO_DO_MEIO, PREFIXO_DA_FORMA) if por_escolher else (PREFIXO_DA_FORMA,)
    if not any(o.id.startswith(prefixos) for o in aberta.opcoes):
        return False
    dito = frase_limpa(texto)
    return _DIZ_UM_MEIO.fullmatch(dito) is not None or diz_uma_posicao(dito)


async def _pedir(
    deps: Dependencias, estado: Mapping[str, Any], order_id: str, meio: str | None = None
) -> MeiosDaEncomenda:
    """Com uma repeticao se o COM nao respondeu: o mesmo pedido outra vez nao muda nada."""
    if deps.meios_da_encomenda is None:
        raise MeioPorMudar()

    def pedir() -> MeiosDaEncomenda:
        return deps.meios_da_encomenda.pedir(
            tenant_id=str(estado["tenant_id"]),
            contact_id=str(estado["contact_id"]),
            order_id=order_id,
            turn_id=str(estado["turn_id"]),
            meio=meio,
        )

    try:
        return await asyncio.to_thread(pedir)
    except MeioPorMudar as erro:
        if erro.motivo:
            raise
        return await asyncio.to_thread(pedir)


async def ha_outro_meio(deps: Dependencias, estado: Mapping[str, Any], order_id: str) -> bool:
    """Se este pedido pode mudar de meio. Uma leitura que falha so tira o botao."""
    if not deps.meios:
        return False
    try:
        return bool((await _pedir(deps, estado, order_id)).outros)
    except MeioPorMudar:
        return False


async def como_se_paga(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-681. A quem pergunta como se paga sem ter pedido: os meios da loja, e que os dados vem com ele.

    **Nunca um IBAN solto**: o dinheiro entrava sem encomenda a que pertenca, e fora dos limites. Sem a lista
    (o COM em baixo, a escolha desligada), diz-se o resto.
    """
    from .linhas import carrinho_vivo  # le as encomendas, que leem este ficheiro

    meios: tuple[str, ...] = ()
    if deps.meios and deps.meios_da_encomenda is not None:
        try:
            meios = await asyncio.to_thread(
                deps.meios_da_encomenda.da_loja,
                tenant_id=str(estado["tenant_id"]),
                contact_id=str(estado["contact_id"]),
                turn_id=str(estado["turn_id"]),
            )
        except MeioPorMudar:
            pass
    partes = [TEXTOS_DOS_MEIOS["paga_se_com"], *(f"- {MEIO_POR_EXTENSO[m]}" for m in meios)] if meios else []
    resposta = _resposta_estatica("\n".join((*partes, TEXTOS_DOS_MEIOS["os_dados_vem_com_o_pedido"])))
    vivo = carrinho_vivo(deps, estado)
    if vivo is not None:
        continuar: tuple[str, ...] = (f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}",)
    else:
        continuar = (OPCAO_VER_O_MENU,) if deps.menu_de_entrada else ()
    resposta["draft"]["botoes"] = (*continuar, BOTAO_HUMANO)
    return resposta


async def mudar_de_meio(
    deps: Dependencias, estado: Mapping[str, Any], order_id: str, meio: str | None
) -> dict[str, Any]:
    """Sem `meio`, pergunta por qual; com ele, muda. Resposta fixa, que segue para o `send`."""
    try:
        lido = await _pedir(deps, estado, order_id, meio)
    except MeioPorMudar as erro:
        if not erro.motivo:
            return _dizer("por_mudar")
        if erro.motivo == LOJA_SEM_MEIOS:
            return _dizer("nao_ha_outra")
        if erro.motivo == POR_ACEITAR:
            return _dizer("por_aceitar")
        if erro.motivo != MEIO_INACTIVO:
            return _dizer("ja_nao_muda")
        try:
            agora = await _pedir(deps, estado, order_id)
        except MeioPorMudar:
            return _dizer("por_mudar")
        return _qual(agora, "indisponivel_no_pedido")
    if meio is None:
        return _qual(lido, "mudar_para")
    if not lido.mudou:
        return _dizer("ja_e_essa", f"{PREFIXO_DE_RETOMAR}{lido.numero_publico}", BOTAO_HUMANO)
    texto = TEXTOS_DOS_MEIOS["mudou_para_numerario" if meio in _NUMERARIO else "mudou"]
    resposta = _resposta_estatica(texto.format(meio=MEIO_POR_EXTENSO[meio]))
    if meio not in _NUMERARIO:
        # Quem mudou e voltou atras antes de a cobranca se trocar fica com a que tinha, e nao vem
        # mensagem nenhuma: o botao da-lhe os dados.
        resposta["draft"]["botoes"] = (f"{PREFIXO_DE_RETOMAR}{lido.numero_publico}",)
    return resposta


def _qual(lido: MeiosDaEncomenda, texto: str) -> dict[str, Any]:
    if not lido.outros:
        return _dizer("nao_ha_outra")
    ids = [f"{PREFIXO_DA_FORMA}{m}:{lido.numero_publico}" for m in lido.outros]
    resposta = _resposta_estatica(TEXTOS_DOS_MEIOS[texto])
    resposta["draft"]["botoes"], resposta["draft"]["lista"] = traduzir(
        PERGUNTAS["mudar_de_meio"], tuple(Opcao(i, titulo_do_botao(i)) for i in ids)
    )
    return resposta


def _dizer(texto: str, *botoes: str) -> dict[str, Any]:
    resposta = _resposta_estatica(TEXTOS_DOS_MEIOS[texto])
    resposta["draft"]["botoes"] = botoes or (BOTAO_HUMANO,)
    return resposta


__all__ = [
    "como_se_paga",
    "encomenda_do_toque",
    "escreveu_um_meio",
    "ha_outro_meio",
    "meios_do_carrinho",
    "mudar_de_meio",
    "toque_no_meio",
]
