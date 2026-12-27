"""A ponte Python -> TypeScript para o `screen` do KAM-088 (KAM-222).

O motor do screening so existe em `packages/core-ts/src/screening/`, e a porta
Python (`PortaDeScreening` de `kamba_core.catalogo.screening`) e o contrato
dele. **Nao ha segundo motor em Python.** Este adaptador chama o `screen` pela
12.a rota da API interna do COM (`POST /internal/screen`, nota em
`services/com/src/screening/index.ts`), pelo mesmo `ClienteDoCom` das tools de
comercio, com o `com_internal_token` e o `x-kamba-tenant`.

## O sujeito e do adaptador

O `PortaDeScreening` nao tem sujeito na assinatura: foi escrito para o produto
do Catalogo AI. O sujeito e do adaptador, e a rota aceita dois: o das condicoes
de um orcamento (KAM-123, `CHECK` desde a revisao `0074`) e o `produto`
(KAM-119). O `produto` abriu quando a re-analise passou a comparar o
`conteudo_sha256` (`SQL_POR_REANALISAR`): uma decisao gravada por aqui com outro
texto ja nao faz a re-analise saltar o produto publicado. O `conferir_condicoes`
continua a so aceitar uma porta das condicoes (`orcamento/regras.py`), e por
isso nao grava `produto` com o `quote_id`.

## A categoria declarada, quando nao ha

`None` vai como `null`, e o COM usa a categoria declarada do tenant (a da
decisao de categoria mais recente). E o caso das condicoes, que nao tem
categoria propria.

## A finalidade e o prazo viajam com o pedido (KAM-230)

O adaptador manda ao COM a **finalidade de transferencia** do sujeito
(`FINALIDADE_DO_SUJEITO`) e o **prazo** que lhe sobra (`prazo_ms`, o seu
`timeout_ms`). O COM confere a finalidade com a tabela dele e passa-a ao
classificador, cuja rota no AGR consulta o *gate* de destino com ela, e nao
com a do papel: as condicoes de um orcamento tem finalidade propria (decisao do
fundador de 2026-11-20, opcao B), e a do catalogo nunca as cobre. O prazo corta
a espera do COM pelo classificador e a da rota pelo modelo, para que a decisao
gravada seja a de uma resposta que alguem ainda le.

## *Fail-closed*, e sem texto

Tudo o que nao seja um 200 com um resultado de forma fechada **levanta**: um
erro do COM, um *timeout*, uma decisao fora do dominio, uma regra que nao e
cadeia. Quem chama trata a excepcao como `screening_indisponivel` e recusa. Nem a
mensagem da excepcao nem o registo levam os textos: e texto do dono ou do
cliente, e o ADR-010 nao o deixa sair para um registo.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from kamba_core.catalogo.screening import (
    DECISOES,
    PERMITIDA,
    REGRA_REVISAO_PENDENTE,
    SEM_LEITURA,
    ResultadoDoScreen,
)
from kamba_core.destinos import FINALIDADE_CLASSIFICACAO, FINALIDADE_CONDICOES, FINALIDADE_CONTEUDO

from .com import ClienteDoCom

#: A rota do COM. Igual a da constante `ROTAS` de `services/com/src/api/interna.ts`.
ROTA: Final = "/internal/screen"

#: Os sujeitos que o COM aceita na rota (`SUJEITOS_DA_ROTA`): o das condicoes
#: (KAM-222), o `produto` (KAM-119) e o `conteudo` do modulo social (KAM-121,
#: decisao 1 do fundador de 2026-11-20). Nunca a `categoria`, que e do onboarding.
SUJEITOS: Final = ("condicoes", "produto", "conteudo")

#: O sujeito das condicoes de um orcamento, e o de um produto do Catalogo AI.
SUJEITO_DAS_CONDICOES: Final = "condicoes"
SUJEITO_DO_PRODUTO: Final = "produto"
#: O de um item do social, o tema e depois a legenda, com o `content_item_id`
#: como `sujeito_ref` (decisao 1 do fundador de 2026-11-20).
SUJEITO_DO_CONTEUDO: Final = "conteudo"

#: A finalidade de transferencia de cada sujeito (KAM-230). Igual a do
#: `FINALIDADE_DO_SUJEITO` de `services/com/src/screening/index.ts`, que a
#: confere: um ensaio le o TypeScript e exige a mesma tabela.
FINALIDADE_DO_SUJEITO: Final = {
    SUJEITO_DAS_CONDICOES: FINALIDADE_CONDICOES,
    SUJEITO_DO_CONTEUDO: FINALIDADE_CONTEUDO,
    SUJEITO_DO_PRODUTO: FINALIDADE_CLASSIFICACAO,
}

#: O tecto de uma chamada. O classificador do `screen` tem 15 s
#: (`TEMPO_MAXIMO_MS` do `classificador.ts`), e o COM grava depois: vinte
#: segundos sao essa espera mais a gravacao, e nao um alvo.
TEMPO_MAXIMO_MS: Final = 20_000


class ScreeningIndisponivelError(RuntimeError):
    """O `screen` nao respondeu com um resultado valido. Sem texto na mensagem."""


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O `ctx` que o `ClienteDoCom.chamar` le: tenant, vertical e o fio do pedido."""

    tenant_id: str
    vertical: str
    turn_id: str


def _resultado(valor: Mapping[str, Any], *, do_produto: bool = False) -> ResultadoDoScreen:
    """O resultado do COM, lido contra a forma fechada, ou levanta.

    **No `produto` le-se tambem o `publicavel`** (KAM-119): o `assertPublishable`
    do mesmo conteudo, depois de gravada a decisao. Uma `permitida` que nao e
    publicavel — uma `condicional` anterior do mesmo texto espera por humano —
    chega ao pipeline como `condicional` com a `revisao_pendente` no fim, que e
    o que o `publish-product` vai recusar. Sem o campo, levanta.

    **Sem leitura do classificador** (KAM-500) a resposta e o que ja la estava: um
    texto aprovado antes continua aprovado, uma recusa anterior continua a ser uma
    recusa, e so sem nenhuma das duas e que falta ler.
    """
    decisao = valor.get("decisao")
    regras = valor.get("regras")
    versao = valor.get("versao_politica")
    confianca = valor.get("confianca")
    if not isinstance(decisao, str) or decisao not in DECISOES:
        raise ScreeningIndisponivelError("decisao fora do dominio")
    if not isinstance(regras, list) or not all(isinstance(r, str) for r in regras):
        raise ScreeningIndisponivelError("regras fora da forma")
    if not isinstance(versao, str) or not versao:
        raise ScreeningIndisponivelError("versao da politica em falta")
    if isinstance(confianca, bool) or not isinstance(confianca, (int, float)):
        raise ScreeningIndisponivelError("confianca fora da forma")
    if do_produto:
        publicavel = valor.get("publicavel")
        if not isinstance(publicavel, bool):
            raise ScreeningIndisponivelError("publicavel em falta")
        sem_leitura = regras[-1:] == [SEM_LEITURA]
        if publicavel:
            # Uma pessoa pode ter aprovado o que o motor volta a achar duvidoso (KAM-503): a decisao dela vale.
            return ResultadoDoScreen(
                decisao=PERMITIDA,
                regras=tuple(regras[:-1] if sem_leitura else regras),
                versao_politica=versao,
                confianca=float(confianca),
            )
        if decisao == PERMITIDA or (sem_leitura and valor.get("motivo") in ("bloqueada", "por_rever")):
            return ResultadoDoScreen(
                decisao="condicional",
                regras=(*regras, REGRA_REVISAO_PENDENTE),
                versao_politica=versao,
                confianca=0.0,
            )
    return ResultadoDoScreen(
        decisao=decisao, regras=tuple(regras), versao_politica=versao, confianca=float(confianca)
    )


@dataclass(frozen=True, slots=True)
class ScreeningPeloCom:
    """O `PortaDeScreening` sobre o COM, para um sujeito."""

    cliente: ClienteDoCom
    sujeito_tipo: str
    #: A vertical que o `actor` do COM nomeia (`grafo-<vertical>`).
    vertical: str
    timeout_ms: int = TEMPO_MAXIMO_MS

    def __post_init__(self) -> None:
        if self.sujeito_tipo not in SUJEITOS:
            raise ValueError(f"sujeito fora de {', '.join(SUJEITOS)}")

    nome = "screening-pelo-com"

    def screen(
        self,
        tenant_id: str,
        sujeito_ref: str,
        categoria_declarada: str | None,
        textos: Sequence[str],
        *,
        tecto_s: float | None = None,
    ) -> ResultadoDoScreen:
        # KAM-244: o menor do tecto da porta e do que sobra do prazo da
        # invocacao. Sem tempo nao se chama o COM: a falha e fechada, como a de
        # um COM que nao responde.
        tecto = self.timeout_ms if tecto_s is None else int(min(self.timeout_ms, tecto_s * 1000))
        if tecto <= 0:
            raise ScreeningIndisponivelError("sem_tempo")
        ctx = _Ctx(tenant_id=tenant_id, vertical=self.vertical, turn_id=uuid.uuid4().hex)
        corpo = {
            "sujeito_tipo": self.sujeito_tipo,
            "sujeito_ref": sujeito_ref,
            "categoria_declarada": categoria_declarada,
            "textos": list(textos),
            "finalidade": FINALIDADE_DO_SUJEITO[self.sujeito_tipo],
            # O mesmo tecto do transporte: e o que o COM tem para responder.
            "prazo_ms": tecto,
        }
        try:
            valor = self.cliente.chamar(ROTA, ctx, corpo, tecto)
        except Exception as excepcao:  # noqa: BLE001 — qualquer falha e fechada
            # O `ErroDeBackend` diz o codigo e a rota, e nao o corpo. Mesmo
            # assim nao se encadeia a mensagem: a classe basta a quem opera.
            raise ScreeningIndisponivelError(type(excepcao).__name__) from None
        return _resultado(valor, do_produto=self.sujeito_tipo == SUJEITO_DO_PRODUTO)
