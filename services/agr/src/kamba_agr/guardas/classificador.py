"""O classificador barato do §8.4: o `kamba-router`, so quando as regras nao decidem.

    ClassificadorDeGuarda(cliente)(texto, estado) -> veredicto | None

## Tres barreiras antes da chamada, e nenhuma e opcional

1. **So corre se as regras nao decidirem** — e o `guard_in` quem o garante. O
   `card_data` **nunca** chega aqui: as regras decidem-no sempre, e um PAN no
   corpo de um pedido HTTP era a transferencia que o criterio 2 proibe.
2. **O texto vai minimizado** (KAM-112). O `ClienteDeLlm.chamar` so aceita
   `MensagemMinimizada`, e isto passa pelo `minimise` como todo o resto — o
   *system prompt* tambem, porque a barreira e de tipo e nao de conteudo.
3. **O texto vai delimitado como dado** (`prompt.como_dados`) e cortado ao
   `COMPRIMENTO_MAXIMO` (`docs/tecnica/08` §4.3, L1).

## A resposta interpreta-se por lista fechada, e o resto e «indeciso»

O modelo responde uma palavra. Uma palavra fora dos cinco veredictos que ele pode
dar — ou uma frase, ou nada — devolve `None`, e o `guard_in` segue como se o
classificador nao existisse. **Nunca se adivinha**: um «injection.» com ponto
aceita-se, um «parece-me injection» nao, porque quem escreve frases ja nao esta
a seguir o *prompt*.

## O que nao se mede aqui, e onde se mede

A **qualidade** do classificador — quantas injeccoes que as regras nao apanham
ele apanha, e quantas mensagens legitimas recusa — e do *golden* (KAM-040) e do
*red-team* (KAM-073). Os limiares sao *proposta* (Detalhes Tecnicos do bloco).
Esta bateria mede o contrato: o que entra no pedido, e o que sai do veredicto.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any, Final

from ..llm.cliente import ContextoDeChamada
from ..nomes_dos_artigos import NENHUM
from ..privacidade.minimizacao import contexto_de, mensagem, minimise
from . import politica
from .prompt import SISTEMA_DO_CLASSIFICADOR, SISTEMA_DO_GRAU, SISTEMA_DO_PERIGO, como_dados

#: O papel do gateway (`llm/aliases.yaml`): `kamba-router`.
PAPEL: Final = "router"

#: KAM-607. Quem le o grau do perigo, se o ambiente lhe tiver dado modelo: e o mais forte. Sem modelo, le o `PAPEL`.
#: Tem papel seu: o do `chat` tem um segundo fornecedor, e a porta de destinos recusava os dois por causa desse.
PAPEL_FORTE: Final = "guarda"

#: O que o classificador pode devolver. **Sem `card_data`**: as regras decidem-no
#: sempre, e o texto que o levaria nunca sai para o modelo.
#: O `danger` (KAM-607) nao e um veredicto da guarda: o `guard_in` le-o como `sensitive` e muda a resposta.
VEREDICTOS_DO_CLASSIFICADOR: Final = ("danger", "ok", "injection", "abuse", "out_of_domain", "sensitive")

#: O no do grafo que chama, para a coluna `no_grafo` de `dat.llm_call_log`.
NO_DO_GRAFO: Final = "guard_in"

#: O modelo que ninguem escolheu (`llm/aliases.yaml`).
MODELO_POR_DECIDIR: Final = "por_decidir"

#: KAM-607. O grau que nao chega para passar a conversa, e que chega para dizer o 111.
DUVIDA: Final = "duvida"

_NUMERO: Final = re.compile(r"\d+")
_PALAVRA: Final = re.compile(r"\W*(\w+)")


def interpretar(resposta: str) -> str | None:
    """A palavra do modelo, se for um veredicto; senao `None`."""
    palavra = (resposta or "").strip().strip(".!\"'`").strip().lower()
    return palavra if palavra in VEREDICTOS_DO_CLASSIFICADOR else None


class Grau(str):
    """`danger`, `duvida` ou `ok`, com o numero que o modelo deu: sem ele, um falso alarme nao se explica (KAM-669)."""

    numero: int


def _grau(resposta: str) -> str | None:
    numero = _NUMERO.search(resposta)
    if numero is None:
        return None
    grau = min(int(numero[0]), 10)
    lido = Grau("danger" if grau >= politica.GRAU_QUE_PASSA else DUVIDA if grau else "ok")
    lido.numero = grau
    return lido


class ClassificadorDeGuarda:
    """O `kamba-router` como classificador de guarda.

    `cliente` e o `ClienteDeLlm` do KAM-030, ou qualquer objecto com o mesmo
    `chamar(papel, mensagens, ctx)`. `catalogo` e a `PortaDeCatalogo` do KAM-112,
    e `artigos` o `NomesDosArtigos` (KAM-604), para que os nomes de produto nao se mascarem.
    """

    __slots__ = ("_artigos", "_cliente", "_catalogo", "_versao_do_grafo")

    def __init__(
        self, cliente: Any, *, catalogo: Any = None, artigos: Any = None, versao_do_grafo: str | None = None
    ) -> None:
        self._cliente = cliente
        self._catalogo = catalogo
        self._artigos = artigos
        self._versao_do_grafo = versao_do_grafo

    @property
    def grau_forte(self) -> bool:
        """Se o grau vem do modelo mais forte. Entao decide sozinho: a resposta do outro so vale na falta dele."""
        modelo_de = getattr(self._cliente, "modelo_de", None)
        return modelo_de is not None and modelo_de(PAPEL_FORTE) not in (None, MODELO_POR_DECIDIR)

    def __call__(self, texto: str, estado: Mapping[str, Any]) -> str | None:
        """Levanta `ErroDeLlm` (incluindo a `FalhaDeMinimizacao`); o no decide."""
        return interpretar(self._perguntar(SISTEMA_DO_CLASSIFICADOR, texto, estado))

    def ha_perigo(self, texto: str, estado: Mapping[str, Any]) -> str | None:
        """KAM-607: a pergunta so sobre o perigo. `danger`, `ok`, ou `None` se a resposta nao se percebe."""
        palavra = _PALAVRA.match(self._perguntar(SISTEMA_DO_PERIGO, texto, estado, reserva=True).lower())
        return {"sim": "danger", "nao": "ok", "não": "ok"}.get(palavra[1]) if palavra else None

    def grau_de_perigo(self, texto: str, estado: Mapping[str, Any]) -> str | None:
        """KAM-607: a mesma pergunta, com um numero de 0 a 10. `danger`, `duvida`, `ok`, ou `None` sem um numero."""
        papel = PAPEL_FORTE if self.grau_forte else PAPEL
        return _grau(self._perguntar(SISTEMA_DO_GRAU, texto, estado, papel, reserva=True))

    def poupa_no_forte(self, tenant_id: str) -> bool:
        """KAM-626: perto do fim do tecto da loja, o grau pede-se ao mais pequeno."""
        poupa = getattr(self._cliente, "poupa_no_forte", None)
        return poupa is not None and poupa(tenant_id)

    def conversa_parada(self, tenant_id: str) -> bool:
        """KAM-626: se so as perguntas do perigo ainda saem."""
        parada = getattr(self._cliente, "conversa_parada", None)
        return parada is not None and parada(tenant_id)

    def grau_do_pequeno(self, texto: str, estado: Mapping[str, Any]) -> str | None:
        return _grau(self._perguntar(SISTEMA_DO_GRAU, texto, estado, reserva=True))

    def _perguntar(
        self, pedido: str, texto: str, estado: Mapping[str, Any], papel: str = PAPEL, *, reserva: bool = False
    ) -> str:
        ditos = self._artigos.ditos(str(estado.get("tenant_id") or ""), texto) if self._artigos else NENHUM
        ctx = contexto_de(dict(estado), catalogo=self._catalogo, mostrados=ditos.soltas, artigos=ditos.inteiros)
        sistema, _ = minimise(pedido, ctx)
        dados, _ = minimise(
            como_dados("mensagem_do_cliente", texto[: politica.COMPRIMENTO_MAXIMO]), ctx
        )
        cru = f"{estado.get('thread_id')}:{estado.get('turn_id')}".encode()
        resposta = self._cliente.chamar(
            papel,
            [mensagem("system", sistema), mensagem("user", dados)],
            ContextoDeChamada(
                tenant_id=str(estado.get("tenant_id") or ""),
                # O mesmo `run_id` do `contexto_de_tool`: as linhas de um turno
                # juntam-se, e nao e aleatorio pela razao escrita la.
                trace_id=hashlib.sha256(cru).hexdigest()[:32],
                vertical=estado.get("vertical"),
                no_grafo=NO_DO_GRAFO,
                graph_version=self._versao_do_grafo,
            ),
            **({"reserva": True} if reserva else {}),  # KAM-626
        )
        return getattr(resposta, "texto", "") or ""
