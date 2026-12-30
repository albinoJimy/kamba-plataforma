"""A mensagem do cliente, segura para persistir: a unica via para a janela.

    mensagem_do_cliente(texto) -> {"role": "user", "content": <seguro>}

## Porque e que a redaccao tem de acontecer **antes** do `ainvoke`

O criterio 2 diz «redigido **antes** de qualquer persistencia», e o criterio 7
«o conteudo sensivel **nao** e persistido». O `guard_in` e o terceiro no a
correr — e mediu-se o que isso quer dizer: com um *checkpointer*, o LangGraph
grava a **entrada** do `ainvoke` antes do primeiro no, pelo que um PAN que
entre na janela `messages` fica no *checkpoint* de entrada (`lg.checkpoints` /
`lg.checkpoint_writes`) **mesmo que o `guard_in` o redija a seguir**. Medido com
o `InMemorySaver` em `test_guardas.py::TestPrivacidade`: o PAN cru na entrada
aparece no *saver*; o mesmo PAN por esta funcao, nao.

Logo ha duas barreiras e nao uma:

1. **Esta funcao**, que quem enche a janela tem de usar. O `agent_invocation`
   nao traz o corpo (ver o cabecalho do `verticais/vendedor/leitura.py`); desde o
   KAM-223 traz o `message_id` de uma fonte persistida, e o `turno.py` le o
   texto por ele (`mensagens.py`) e pu-lo na janela **por aqui**, antes do
   `ainvoke`. A convencao **e imposta por maquina**: o
   `test_guardas.py::TestUmaSoVia` recusa uma mensagem `user` construida em
   `src/` fora deste modulo.
2. **O `guard_in`**, que substitui a mensagem na janela (pelo `id`, que e o
   que o redutor `add_messages` entende) quando ela chega crua. Protege todos
   os *checkpoints* depois dele, e **nao** o de entrada — por isso e a segunda.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .regras import MARCA_PERIGO, MARCA_SENSIVEL, e_perigo, e_sensivel, redigir_cartao


def texto_seguro(texto: str) -> str:
    """O texto sem PAN nem IBAN, e sem nada se for de assunto sensivel."""
    redigido = redigir_cartao(texto)
    if not e_sensivel(redigido):
        return redigido
    return MARCA_PERIGO if e_perigo(redigido) else MARCA_SENSIVEL


def mensagem_do_cliente(texto: str, identificador: str | None = None) -> dict[str, str]:
    """A mensagem do cliente para a janela `messages`. A unica via.

    O `identificador` e opcional (KAM-223), e vai para o `id` da mensagem: o
    executor passa o `message_id` da
    `platform.agent_messages`, e e por ele que o redutor `add_messages`
    **substitui** em vez de acrescentar — um turno repetido sobre o mesmo
    *checkpoint* nao poe a mesma mensagem duas vezes na janela, e o
    `substituicao_na_janela` tem por onde a trocar.
    """
    mensagem = {"role": "user", "content": texto_seguro(texto)}
    if identificador is not None:
        mensagem["id"] = identificador
    return mensagem


def mascara_na_janela(identificadores: Iterable[str], marca: str) -> list[Any]:
    """As mensagens do cliente com estes ids, trocadas pela `marca` (KAM-395).

    Para quem ja entregou o texto a quem o cifra, e nao o quer na janela que vai ao modelo. Uma sem
    `id` nao se pode substituir, e fica de fora.
    """
    from langchain_core.messages import HumanMessage

    return [HumanMessage(content=marca, id=quem) for quem in identificadores if quem]


def textos_na_janela(textos: Mapping[str, str]) -> list[Any]:
    """As mensagens do cliente com o texto delas, por `id`, no lugar de uma marca (KAM-395).

    Para o que se tirou da janela a pensar que era uma morada, e afinal era outra conversa.
    """
    from langchain_core.messages import HumanMessage

    return [HumanMessage(content=texto_seguro(texto), id=quem) for quem, texto in textos.items()]


def substituicao_na_janela(estado: Mapping[str, Any]) -> list[Any]:
    """As mensagens do cliente deste turno, redigidas, se chegaram cruas a janela.

    **Todas as que vem depois da ultima resposta do assistente**, e nao so a
    ultima: um lote coalescido traz varias, e a revisao adversarial mediu que um
    PAN na penultima ficava em todos os *checkpoints* seguintes (achado 16).

    Devolve a lista para o delta do no (o redutor substitui pelo `id`), ou uma
    lista vazia se ja estavam seguras ou nao tem `id`.
    """
    from langchain_core.messages import HumanMessage

    trocas: list[Any] = []
    for item in reversed(list(estado.get("messages") or ())):
        papel = item.get("role") if isinstance(item, Mapping) else getattr(item, "type", None)
        if papel in ("assistant", "ai"):
            break
        if papel not in ("user", "human"):
            continue
        conteudo = item.get("content") if isinstance(item, Mapping) else getattr(item, "content", "")
        identificador = item.get("id") if isinstance(item, Mapping) else getattr(item, "id", None)
        if not isinstance(conteudo, str) or not identificador:
            continue
        seguro = texto_seguro(conteudo)
        if seguro != conteudo:
            trocas.append(HumanMessage(content=seguro, id=identificador))
    return list(reversed(trocas))


def sem_o_turno(estado: Mapping[str, Any], marca: str = MARCA_SENSIVEL) -> list[Any]:
    """As mensagens deste turno trocadas pela marca, quando quem decidiu nao foi uma lista (KAM-604)."""
    ids: list[str] = []
    for item in reversed(list(estado.get("messages") or ())):
        papel = item.get("role") if isinstance(item, Mapping) else getattr(item, "type", None)
        if papel in ("assistant", "ai"):
            break
        identificador = item.get("id") if isinstance(item, Mapping) else getattr(item, "id", None)
        if papel in ("user", "human") and identificador:
            ids.append(identificador)
    return mascara_na_janela(reversed(ids), marca)
