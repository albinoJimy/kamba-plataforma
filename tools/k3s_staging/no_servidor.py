"""O que o servidor de `staging` pode medir sozinho, e a lista do que se lhe pede (KAM-608).

O *job* `medir` (`tools/release/medir.py`) corre o `lote` do KAM-470 dentro do cluster, a partir da release assinada. O que
ele mede vem do ficheiro `PEDIDO`, que passa pelos gates como o resto:

    [{"pedido": "lote-66", "medicoes": ["carrinho", "frases"]}]

**O `pedido` e a chave.** Um nome ja medido nao se mede outra vez: um lote que nao mude o ficheiro nao repete as medicoes
do anterior. Para medir, **acrescenta-se** um. O que la estava fica: se duas releases se seguirem, a segunda ainda traz o
pedido da primeira. Medem-se um a um, por ordem. A lista vazia e nada a fazer.

`FORA` sao as que ficam para uma pessoa: as que pedem ao cluster mais do que a conta `medidor` pode, e as que mandam
mensagens ao dono verdadeiro ou mexem no que ja la estava.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import aplicar

PEDIDO = Path("infra/k3s/staging/medicoes.json")
#: *Proposta*. O tempo de cada uma varia: as que nao couberem no `Job` ficam em «não correu» (`lote --prazo`).
MAXIMO = 15
_NOME = re.compile(r"[a-z0-9][a-z0-9.-]{0,59}")

#: As que o servidor nao corre, e porque. Um ensaio recusa uma medicao nova que peca mais do que a conta pode e nao esteja aqui.
FORA = {
    "escolhas": "para e liga o `litellm`",
    "lembretes": "troca o Pod do `com`",
    "passagem-com-motivo": "para e liga o Chatwoot",
    "passagem-falhada": "para e liga o Chatwoot",
    "passagem-por-configurar": "muda o molde do HND e troca os Pods",
    "purga-das-conversas": "cria um `Job` que apaga, e pede uma autorizacao de cada vez",
    "segunda-pessoa": "manda uma mensagem ao dono verdadeiro",
    "retidos": "pede duas pessoas na consola",
    "encomendas-de-ensaio": "nao mede: fecha encomendas antigas, e pede uma autorizacao de cada vez",
    "frases-de-perigo": "antes dela uma pessoa confirma que ninguem tem avisos ligados no Chatwoot",
    "trocar": "nao mede: troca um segredo",
    "avisos-por-sms": "a serio manda SMS pagos; corre-se com quem os recebe",
}


def ler(raiz: Path, conhecidas: frozenset[str]) -> list[dict]:
    """Os pedidos, pela ordem. `Recusado` se o ficheiro nao serve: um so que nao preste recusa todos."""
    ficheiro = raiz / PEDIDO
    if not ficheiro.exists():
        return []
    try:
        dados = json.loads(ficheiro.read_text(encoding="utf-8"))
    except ValueError:
        raise aplicar.Recusado(f"{PEDIDO}: nao e JSON") from None
    if not isinstance(dados, list):
        raise aplicar.Recusado(f"{PEDIDO}: tem de ser uma lista")
    for um in dados:
        _conferir(um, conhecidas)
    if len({um["pedido"] for um in dados}) != len(dados):
        raise aplicar.Recusado(f"{PEDIDO}: um `pedido` repete-se")
    return dados


def _conferir(um: object, conhecidas: frozenset[str]) -> None:
    if not isinstance(um, dict) or set(um) != {"pedido", "medicoes"}:
        raise aplicar.Recusado(f"{PEDIDO}: cada um tem `pedido` e `medicoes`, e mais nada")
    pedido, medicoes = um["pedido"], um["medicoes"]
    if not isinstance(pedido, str) or not _NOME.fullmatch(pedido):
        raise aplicar.Recusado(f"{PEDIDO}: o `pedido` sao ate 60 minusculas, algarismos, pontos e hifens")
    if not isinstance(medicoes, list) or not 0 < len(medicoes) <= MAXIMO or not all(isinstance(m, str) for m in medicoes):
        raise aplicar.Recusado(f"{PEDIDO}: `medicoes` e uma lista de 1 a {MAXIMO} nomes")
    if len(set(medicoes)) != len(medicoes):
        raise aplicar.Recusado(f"{PEDIDO}: uma medicao repete-se")
    for nome in medicoes:
        if nome not in conhecidas:
            raise aplicar.Recusado(f"{PEDIDO}: nao conheco `{nome}`")
        if nome in FORA:
            raise aplicar.Recusado(f"{PEDIDO}: `{nome}` nao corre no servidor: {FORA[nome]}")
