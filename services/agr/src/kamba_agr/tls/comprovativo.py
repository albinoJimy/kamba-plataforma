"""O comprovativo da venda: o que o cliente comprou, quanto pagou, como e quando (KAM-407).

O COM le-o da encomenda (`services/com/src/payments/referencia_ao_cliente.ts`), e daqui sai o texto,
o mesmo no aviso de que esta paga (`eventos/handlers.py`) e a quem o volta a pedir na consulta
(`verticais/vendedor/encomendas.py`).

**Nao e factura nem recibo, e di-lo.** «Recibo» e tambem um documento fiscal do Regime Juridico das
Facturas (Decreto Presidencial n.º 71/25, art. 3.º; INDICIO, lido em reproducoes), com mencoes obrigatorias
proprias: por isso esta mensagem chama-se «comprovativo», e nao leva numeracao nem imposto. Se a ressalva chega, a confirmar
por parecer. Uma mensagem fiscal e a D7, fora daqui.

**So existe com a `KAMBA_COMPROVATIVO_DA_VENDA` ligada**: sem ela a leitura do COM traz `None`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from ..saida import TITULO_DO_MEIO

#: Os estados em que ha comprovativo: os do `ESTADOS_COM_COMPROVATIVO` do COM, que um ensaio confronta.
ESTADOS_COM_COMPROVATIVO: Final = ("paga", "em_entrega", "entrega_falhada", "entregue", "em_disputa")

# --------------------------------------------------------------- os textos
#
# *Proposta*, todos: o Armando aprova-os antes de a flag se ligar em producao.

TEXTOS_DO_COMPROVATIVO: Final = {
    "titulo": "Comprovativo do pedido {numero_publico}",
    "linha": "- {qty} × {nome}: {total}",
    "e_mais": "- E mais {quantos} artigos: {total}",
    "entrega": "- Entrega ({zona}): {taxa}",
    "total": "Total: {total}",
    "recebido": "Valor recebido: {recebido}",
    "metodo": "Meio de pagamento: {metodo}",
    "data": "Confirmado em: {data}",
    "ressalva": (
        "Este comprovativo não é factura nem recibo fiscal. Se precisar de factura, escreva «falar com um colega»."
    ),
}

#: O nome de um artigo que ficou guardado sem nome.
NOME_DE_RECURSO: Final = "Artigo"

#: O que se diz do metodo da cobranca quando ele nao e o do meio que o cliente escolheu, ou quando
#: ninguem lho perguntou.
TITULO_DO_METODO: Final = {
    "manual": "Transferência",
    "referencia": "Pagamento por referência",
    "express_push": "Multicaixa Express",
    "cod": "Numerário",
}

#: As linhas que se mostram, e as letras de cada nome: a mensagem inteira fica muito abaixo das 4096
#: da Meta. O carrinho leva dez linhas (`MAXIMO_DE_LINHAS_DO_CARRINHO`), mas nada na base o garante.
MAXIMO_DE_LINHAS: Final = 20
MAXIMO_DO_NOME: Final = 80


class _Ilegivel(ValueError):
    """A leitura nao da um comprovativo certo. O motivo e curto e nao leva valores."""


def _minor(corpo: Mapping[str, Any], campo: str) -> int:
    valor = corpo.get(campo)
    if not (isinstance(valor, str) and valor.isascii() and valor.isdigit()):
        raise _Ilegivel("valor_ilegivel")
    return int(valor)


def _numa_linha(texto: Any, maximo: int = MAXIMO_DO_NOME) -> str:
    """Um nome da loja numa so linha, sem controlos, cortado no maximo."""
    limpo = "".join(c if c.isprintable() else " " for c in texto) if isinstance(texto, str) else ""
    limpo = " ".join(limpo.split())
    return limpo if len(limpo) <= maximo else f"{limpo[: maximo - 1].rstrip()}…"


def _artigos(corpo: Mapping[str, Any], aviso: Callable[[str], None]) -> tuple[list[str], int]:
    """As linhas dos artigos, e a soma delas em centimos."""
    from ..validador.normalizacao import kz_display

    linhas = corpo.get("linhas")
    if not isinstance(linhas, (list, tuple)) or not linhas:
        raise _Ilegivel("sem_linhas")
    escritas: list[str] = []
    soma, por_mostrar = 0, 0
    for i, linha in enumerate(linhas):
        qty = linha.get("qty") if isinstance(linha, Mapping) else None
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
            raise _Ilegivel("quantidade_ilegivel")
        total = _minor(linha, "totalMinor")
        soma += total
        if i >= MAXIMO_DE_LINHAS:
            por_mostrar += total
            continue
        nome = _numa_linha(linha.get("nome"))
        if not nome:
            aviso("nome_de_recurso")
        escritas.append(
            TEXTOS_DO_COMPROVATIVO["linha"].format(
                qty=qty, nome=nome or NOME_DE_RECURSO, total=kz_display(total)
            )
        )
    if len(linhas) > MAXIMO_DE_LINHAS:
        escritas.append(
            TEXTOS_DO_COMPROVATIVO["e_mais"].format(
                quantos=len(linhas) - MAXIMO_DE_LINHAS, total=kz_display(por_mostrar)
            )
        )
    return escritas, soma


def _escrever(
    corpo: Mapping[str, Any],
    *,
    numero_publico: str,
    pago_minor: int,
    meio: str | None,
    lido_em: str,
    aviso: Callable[[str], None],
) -> str:
    from .erros import Fact
    from ..validador.normalizacao import kz_display
    from ..validador.render import datahora_display
    from ..validador.veredicto import validar

    t = TEXTOS_DO_COMPROVATIVO
    if corpo.get("currency") != "AOA":
        raise _Ilegivel("outra_moeda")
    itens, soma = _artigos(corpo, aviso)
    entrega = corpo.get("entrega")
    if entrega is not None:
        taxa = _minor(entrega, "taxaMinor") if isinstance(entrega, Mapping) else None
        if taxa is None:
            raise _Ilegivel("entrega_ilegivel")
        soma += taxa
        itens.append(t["entrega"].format(zona=_numa_linha(entrega.get("zona")), taxa=kz_display(taxa)))
    total = _minor(corpo, "totalMinor")
    if soma != total:
        # Um comprovativo em que as contas nao batem e pior do que nenhum.
        raise _Ilegivel("total_nao_bate")
    metodo = TITULO_DO_MEIO.get(meio or "") or TITULO_DO_METODO.get(str(corpo.get("metodo")))
    if metodo is None:
        raise _Ilegivel("metodo_desconhecido")
    paga_at = corpo.get("pagaAt")
    try:
        data = datahora_display(paga_at)
    except (AttributeError, ValueError) as erro:
        raise _Ilegivel("data_ilegivel") from erro
    texto = "\n".join(
        (
            t["titulo"].format(numero_publico=numero_publico),
            *itens,
            t["total"].format(total=kz_display(total)),
            t["recebido"].format(recebido=kz_display(pago_minor)),
            t["metodo"].format(metodo=metodo),
            t["data"].format(data=data),
            t["ressalva"],
        )
    )
    facts = (
        Fact("comprovativo", "order_number", numero_publico, lido_em),
        Fact("comprovativo", "total", total, lido_em),
        Fact("comprovativo#recebido", "total", pago_minor, lido_em),
        Fact("comprovativo", "datetime", paga_at, lido_em),
        # Os artigos levam nomes da loja, com algarismos («Air Max 90»): cada linha e a prova dela.
        *(Fact(f"comprovativo#{i}", "store_line", item, lido_em) for i, item in enumerate(itens)),
    )
    if not validar(texto, facts).ok:
        raise _Ilegivel("numero_sem_fact")
    return texto


def texto_do_comprovativo(
    corpo: Any,
    *,
    numero_publico: str | None,
    pago_minor: int | None,
    meio: str | None,
    lido_em: str,
    aviso: Callable[[str], None] | None = None,
) -> str | None:
    """O comprovativo pronto a enviar, ou `None` se nao o ha ou se nao se escreve certo.

    **Nunca levanta**: a mesma leitura confirma o pagamento ao cliente, e essa sai sempre. O que nao
    se escreveu diz-se no registo, pelo `aviso`, com o motivo e sem valores nenhuns.

    `meio` e o que o cliente escolheu, so se for o da cobranca paga: quem o confere e quem chama.
    """
    avisar = aviso or (lambda _motivo: None)
    if corpo is None:
        return None
    try:
        if not isinstance(corpo, Mapping) or not numero_publico or pago_minor is None:
            raise _Ilegivel("leitura_incompleta")
        return _escrever(
            corpo,
            numero_publico=numero_publico,
            pago_minor=pago_minor,
            meio=meio,
            lido_em=lido_em,
            aviso=avisar,
        )
    except _Ilegivel as erro:
        avisar(str(erro))
        return None
