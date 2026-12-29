"""O ultimo pedido que o cliente viu, para se saber de qual ele fala a seguir (KAM-587).

So diz **qual**. O estado, o valor e o prazo envelhecem, e leem-se sempre no COM. Tambem nunca autoriza nada: pagar
e cancelar pedem o numero a vista. Importa so o `apoio`, porque o `encomendas.py` escreve aqui e o `leitura.py`
importa-o.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from .apoio import Dependencias

#: Quanto tempo um pedido consultado e «esse». *Proposta*: uma conversa seguida, e nao a de ontem.
PRAZO_DO_PEDIDO_S: Final = 1800.0


def pedido_em_conversa(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """O numero do ultimo pedido que o cliente viu. **Nunca autoriza nada**: o estado dele le-se sempre no COM."""
    visto = estado.get("pedido_visto") or {}
    if not visto.get("numero") or not 0 <= deps.relogio() - float(visto.get("em") or 0) <= PRAZO_DO_PEDIDO_S:
        return None
    return str(visto["numero"])


def viu(deps: Dependencias, numero: str) -> dict[str, Any]:
    """O delta de quem acabou de mostrar **um** pedido. Sem estado, valor nem prazo: isso envelhece."""
    return {"pedido_visto": {"numero": numero, "em": deps.relogio()}}


__all__ = ["PRAZO_DO_PEDIDO_S", "pedido_em_conversa", "viu"]
