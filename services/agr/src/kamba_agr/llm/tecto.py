"""O que ainda sobra do tecto mensal de gasto de uma loja, e para que se guarda (KAM-626).

O LiteLLM recusa tudo quando o gasto da chave chega ao tecto, e com a conversa ia tambem a pergunta do perigo (KAM-607).
Nao ha dinheiro novo: o fim do tecto e que se gasta por outra ordem.

| Gasto do tecto | O que muda |
|---|---|
| `PARTE_DO_FORTE` | o grau do perigo passa do modelo mais forte para as duas perguntas ao mais pequeno, dez vezes mais baratas |
| `PARTE_DA_CONVERSA` | a conversa deixa de chamar o modelo e responde pelo menu; so o perigo continua a perguntar |

Le-se dos cabecalhos de cada resposta do proxy, que e quem impoe o tecto. E memoria deste processo: cada replica aprende
com a primeira resposta que recebe. Sem cabecalhos, tudo fica como antes.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from typing import Final

CABECALHO_DO_GASTO: Final = "x-litellm-key-spend"
CABECALHO_DO_TECTO: Final = "x-litellm-key-max-budget"

#: *Propostas* (dicionario §3.203). O aviso a quem opera sai antes das duas, aos 80%.
PARTE_DO_FORTE: Final = 0.90
#: A mesma do `LIMIAR_DO_ESGOTADO` do `onboarding-lote`: e quando os clientes passam a ler so menus.
PARTE_DA_CONVERSA: Final = 0.95

#: Ao fim deste tempo sem resposta nenhuma, a conversa volta a experimentar. So serve a quem nao escreve texto: cada
#: pergunta do perigo ja diz se o mes recomecou ou se alguem subiu o tecto.
VALIDADE_S: Final = 3600.0


class TectoDasLojas:
    def __init__(self, agora: Callable[[], float] = time.monotonic) -> None:
        self._agora = agora
        self._lidos: dict[str, tuple[float, float]] = {}

    def ler(self, tenant_id: str, cabecalhos: Mapping[str, str]) -> None:
        """Uma resposta do proxy. O que nao se le nao apaga a leitura anterior."""
        try:
            gasto, tecto = (float(cabecalhos[c]) for c in (CABECALHO_DO_GASTO, CABECALHO_DO_TECTO))
        except (KeyError, ValueError):
            return
        if math.isfinite(gasto) and math.isfinite(tecto) and tecto > 0:
            self._lidos[tenant_id] = (gasto / tecto, self._agora())

    def esgotou(self, tenant_id: str) -> None:
        """O proxy recusou por orcamento."""
        self._lidos[tenant_id] = (1.0, self._agora())

    def passou(self, tenant_id: str, parte: float) -> bool:
        lido = self._lidos.get(tenant_id)
        return lido is not None and lido[0] >= parte

    def conversa_parada(self, tenant_id: str) -> bool:
        return self.passou(tenant_id, PARTE_DA_CONVERSA) and self._agora() - self._lidos[tenant_id][1] < VALIDADE_S
