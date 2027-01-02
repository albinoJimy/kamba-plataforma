"""Etapa **sugestoes**: o que mais a loja tem, a quem acabou de juntar um artigo ao carrinho (KAM-413).

So com a `KAMBA_SUGESTOES`. **Uma vez por carrinho**, na resposta ao artigo que entrou:

```text
«Não, obrigado»      o carrinho, com o que falta para o confirmar
um dos produtos      o produto, e o carrinho fica como estava
```

A Meta leva uma accao por mensagem: a lista toma o lugar do «Confirmar» **nessa** resposta, e o passo
seguinte vem a seguir. O que se sugere viaja no `draft["sugestao"]`, que e so deste turno, e a marca no
`cart["sugestao"]`, que dura o que o carrinho durar. **Uma leitura que falha nao tira a resposta**: sai a de
sempre, e a sugestao fica para o artigo seguinte.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any, Final

from ...saida import PREFIXO_DE_SEGUIR
from ...tls.idx import FILTRO_DAS_SUGESTOES
from ...tls.levantamento import PONTO_EM_FALTA
from ...tls.vendedor import LIMITE_DA_QUERY
from ...validador.render import PREFIXO_DE_RESULTADO
from .ajuda import com_o_preco_de_agora
from .apoio import Dependencias, _invocar
from .arestas import PONTO_POR_ESCOLHER
from .linhas import carrinho_vivo
from .meios import meios_do_carrinho
from .perguntas import pergunta_do_id, perguntar
from .textos import TEXTOS_DA_SUGESTAO

def _acabou_de_entrar(deps: Dependencias, estado: Mapping[str, Any], delta: Mapping[str, Any]) -> str | None:
    """O artigo que este turno juntou, se a resposta e so essa: sem recusa, aviso nem pergunta a meio."""
    carrinho = delta.get("cart")
    if (
        not deps.sugestoes
        or estado.get("degradado")
        or not isinstance(carrinho, Mapping)
        or carrinho.get("mudado_em") != estado["turn_id"]
        or carrinho.get("sugestao")
        # O pedido refeito (KAM-398) e o que ele ja tinha escolhido.
        or carrinho.get("refeito_de")
        or carrinho.get("criacao_incerta")
        or carrinho.get("acima_do_maximo")
        or carrinho.get("ponto_em_falta") not in (None, PONTO_EM_FALTA)
        or meios_do_carrinho(deps, carrinho) == ()
        or (delta.get("carrinho_do_turno") or {}).get("recusadas")
        or set(delta.get("avisos") or ()) - {PONTO_POR_ESCOLHER}
    ):
        return None
    antes = {str(l["sku"]) for l in (carrinho.get("antes") or {}).get("linhas") or ()}
    novos = [str(l["sku"]) for l in carrinho["linhas"] if str(l["sku"]) not in antes]
    falado = str((delta.get("ultima_oferta") or {}).get("sku") or "")
    return falado if falado in novos else None


async def com_sugestoes(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` do `cart_build`, com ate tres produtos para juntar ao carrinho."""
    entrou = _acabou_de_entrar(deps, estado, delta)
    if entrou is None:
        return delta
    carrinho = delta["cart"]
    skus = [entrou, *(str(l["sku"]) for l in carrinho["linhas"] if l["sku"] != entrou)]
    nome = next((str(o["nome"]) for o in carrinho["ofertas"] if o["sku"] == entrou), entrou)
    inicio = time.monotonic()
    lido = await _invocar(
        deps,
        estado,
        "search_catalog",
        {"query": nome[:LIMITE_DA_QUERY], "filtros": {FILTRO_DAS_SUGESTOES: json.dumps(skus)}},
    )
    candidatas = {str(c["sku"]): c for c in lido.data.get("candidatos") or ()} if lido.ok else {}
    achado = await com_o_preco_de_agora(
        deps, estado, {s: c for s, c in candidatas.items() if s not in skus}, inicio
    )
    if achado is None:
        return delta
    ofertas, facts = achado
    sugeridos = tuple(o["sku"] for o in ofertas)
    marcado = dict(carrinho, sugestao={"turno": int(estado.get("turn_seq") or 0), "skus": sugeridos})
    return {
        **delta,
        "cart": marcado,
        "ofertas": (*(delta.get("ofertas") or ()), *ofertas),
        "facts": (*(delta.get("facts") or ()), *facts),
        "draft": {**(delta.get("draft") or {}), "sugestao": sugeridos},
    }


def sugeridos_no_turno(estado: Mapping[str, Any]) -> tuple[str, ...]:
    """Os `sku` que este turno sugere; vazio e nada."""
    rascunho = estado.get("draft")
    return tuple(rascunho.get("sugestao") or ()) if isinstance(rascunho, Mapping) else ()


def blocos_da_sugestao(skus: tuple[str, ...], cart_id: str) -> list[dict[str, Any]]:
    return [
        {"type": "text", "text": TEXTOS_DA_SUGESTAO["juntar"]},
        perguntar("sugestao", opcoes="opt", skus=list(skus), saidas=(f"{PREFIXO_DE_SEGUIR}{cart_id}",)),
    ]


def _foi_sugerido(estado: Mapping[str, Any], sku: str) -> bool:
    return sku in (((estado.get("cart") or {}).get("sugestao") or {}).get("skus") or ())


def carrinho_a_que_voltar(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> str | None:
    """O `cart_id` de quem abriu um produto sugerido, para o levar de volta ao carrinho."""
    vivo = carrinho_vivo(deps, estado) if _foi_sugerido(estado, sku) else None
    return str(vivo["cart_id"]) if vivo else None


def pergunta_do_toque(estado: Mapping[str, Any], identificador: str) -> str | None:
    """A pergunta a que um toque responde: um produto sugerido conta na sugestao, e nao nos resultados."""
    sku = identificador.removeprefix(PREFIXO_DE_RESULTADO)
    return "sugestao" if sku != identificador and _foi_sugerido(estado, sku) else pergunta_do_id(identificador)


__all__ = [
    "blocos_da_sugestao",
    "carrinho_a_que_voltar",
    "com_sugestoes",
    "pergunta_do_toque",
    "sugeridos_no_turno",
]
