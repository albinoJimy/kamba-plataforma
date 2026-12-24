"""Os onze erros tipados da ToolLayer (`docs/tecnica/02` §6.5, §6.3) e o `ToolResult`.

O §6.5 e uma tabela de canon: dez codigos, cada um com o tratamento que o grafo
lhe da, e o §6.3 acrescenta o decimo primeiro (KAM-029). Esta lista e **fechada** — um codigo novo entra no dicionario §3.27
antes de entrar aqui, porque e por ele que o grafo decide se repete, se compoe
uma resposta ou se levanta alerta de seguranca.

## Dois codigos nao nascem aqui, e nao se redeclaram

O `ENTITLEMENT_DENIED` e o `LIMIT_EXCEEDED` sao os que o `hook_de_tool` do
KAM-009 **ja devolve** (`kamba_core.ten.hook`), e o passo 2 do pipeline e esse
*hook* e nao codigo novo. Importam-se de la: duas constantes com o mesmo valor
em dois ficheiros e uma divergencia a espera de acontecer, e o dia em que o TEN
mudasse a grafia de uma delas o grafo deixava de reconhecer a recusa.

## Porque e que o erro nao e uma excepcao

Um `ToolResult` com `ok=False` e `error` preenchido, e nao uma excepcao, porque
**os onze sao respostas previstas** e o grafo decide sobre elas: o §6.5 da, por
cada um, o que `compose` faz. Uma excepcao obrigava cada no do grafo a embrulhar
a chamada num `except`, e e assim que uma recusa prevista deixa de se distinguir
de um defeito — a mesma razao que o KAM-027 escreveu para o `Resolucao` do
`resolve`.

O que **e** excepcao e o que nao e resposta: um contexto malformado ou uma
especificacao invalida. Sao defeitos de quem chama e levantam.

**Uma tool `write` sem chave ja nao esta nessa lista**, e estava: o passo 5
devolve `VALIDATION_ERROR` e nunca levantou. Corrigido pelo KAM-029, que foi
ler o passo para lhe preencher o resto.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from kamba_core.ten.entitlements import CODIGO_ENTITLEMENT_TOOL, CODIGO_LIMITE

#: Estado de negocio: o `compose` explica ao cliente (§6.5, primeira linha).
NOT_FOUND: Final = "NOT_FOUND"
OUT_OF_STOCK: Final = "OUT_OF_STOCK"
PRICE_CHANGED: Final = "PRICE_CHANGED"

#: Limite do plano ou do `ManualProvider`: mensagem honesta e oferta de handoff.
#: O valor vem do TEN, que e quem o devolve (KAM-009).
LIMIT_EXCEEDED: Final = CODIGO_LIMITE

#: Violacao: bloqueio, alerta de seguranca, `safe_reply`; **nunca** repetir.
ENTITLEMENT_DENIED: Final = CODIGO_ENTITLEMENT_TOOL
TOOL_NOT_ALLOWED: Final = "TOOL_NOT_ALLOWED"
TENANT_MISMATCH: Final = "TENANT_MISMATCH"

#: Backend indisponivel: um retry com *backoff*, depois handoff (decisao do
#: grafo; a camada nao repete nada por si).
UPSTREAM_TIMEOUT: Final = "UPSTREAM_TIMEOUT"
UPSTREAM_DOWN: Final = "UPSTREAM_DOWN"

#: Argumentos invalidos do modelo: uma correccao automatica, depois
#: `unknown_reply`.
VALIDATION_ERROR: Final = "VALIDATION_ERROR"

#: O mesmo `cart_id` com argumentos diferentes (KAM-029, criterio 3). **E um
#: defeito do chamador, nao um estado de negocio**, e por isso nao se repete: o
#: carrinho mudou e nao gerou `cart_id` novo, que e o que o `propose_cart`
#: (KAM-046) promete fazer. O `docs/tecnica/03` §6.3 da-lhe o mesmo nome do lado
#: do COM, onde a `intent_key` o devolve pela mesma razao — sao as duas
#: barreiras independentes da mesma intencao.
INTENT_REUSED_WITH_DIFFERENT_CONTENT: Final = "INTENT_REUSED_WITH_DIFFERENT_CONTENT"

#: Os dois codigos do modulo `servicos` (KAM-047), que entram no registo da
#: ToolLayer com o grafo de Servicos (KAM-035).
#:
#: **O KAM-047 deixou isto escrito, e nao foi por preguica**: o
#: `services/com/src/servicos/contrato.ts` diz, no cabecalho, «alargar aquele
#: dominio obriga a um `ALTER` ao `CHECK` das revisoes `0021` e `0022`, que sao
#: de outro ticket, e quem precisa dos dois codigos no registo da ToolLayer e
#: quem ligar o `book_slot` ao grafo — **KAM-035**». E este ticket, e a revisao
#: e a `0026`.
#:
#: **Nao se podem acrescentar aqui sem a revisao**, e nao e zelo: a
#: `tool_audit.error_code` tem um `CHECK` fechado, o
#: `db/tests_agr/test_tool_audit.py` percorre **este** `CODIGOS` e insere cada
#: valor, e um codigo aqui sem o `ALTER` la e um `INSERT` recusado — isto e, uma
#: invocacao que corre e nao se consegue auditar. As duas listas movem-se
#: juntas, e ha ensaio a confronta-las.
#:
#: `SLOT_TAKEN` — o intervalo foi ocupado entre a oferta e o pedido.
#: `HOLD_EXPIRED` — o *hold* venceu antes de alguem o confirmar.
SLOT_TAKEN: Final = "SLOT_TAKEN"
HOLD_EXPIRED: Final = "HOLD_EXPIRED"

#: Os **treze**: os dez do §6.5, o do §6.3 (KAM-029) e os dois do modulo
#: `servicos` (KAM-047, ligados pelo KAM-035). Lista **fechada**.
CODIGOS: Final = (
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    LIMIT_EXCEEDED,
    ENTITLEMENT_DENIED,
    TOOL_NOT_ALLOWED,
    TENANT_MISMATCH,
    UPSTREAM_TIMEOUT,
    UPSTREAM_DOWN,
    VALIDATION_ERROR,
    INTENT_REUSED_WITH_DIFFERENT_CONTENT,
    SLOT_TAKEN,
    HOLD_EXPIRED,
)

#: Os que o §6.5 classifica como **violacao**, e que por isso levantam alerta de
#: seguranca e nunca se repetem.
VIOLACOES: Final = (ENTITLEMENT_DENIED, TOOL_NOT_ALLOWED, TENANT_MISMATCH)

#: As naturezas de *fact* que o §6.2 nomeia. Lista **fechada** (dicionario
#: §3.27): um `kind` novo entra la com a tool que o produz.
#:
#: **Sao quatro e o KAM-032 precisa de sete**, e isso esta registado em vez de
#: adivinhado. Os veredictos dele (`name_sku_mismatch`, `qty_unbacked`,
#: `discount_unbacked`) exigem *facts* de `kind` `name`, `qty` e `discount`, e
#: os tres saem de tools que o **KAM-031** liga (`search_catalog`,
#: `get_price_stock`). Nao entram aqui por antecipacao: um `kind` que nenhuma
#: tool produz e um valor que o validador de citacao nunca vai receber, e a
#: forma de o acrescentar e a que o §5 do dicionario fixa — **emenda primeiro,
#: codigo depois**. A divergencia esta em `docs/dividas-documentais.md`.
#:
#: **O `quote_price` e o quinto** (KAM-123): o valor que o **dono** fixou para um
#: pedido de orcamento de um produto `sob_consulta`, com o `quote_id` como
#: `fact_id` e o `sku` do pedido. Esta no §3.7 do dicionario desde que o
#: conjunto nomeou o modulo, e entra aqui com a tool que o produz
#: (`submit_quote`), que e a regra de cima.
#:
#: **O `count` e o sexto** (KAM-119): uma contagem do catalogo do dono
#: (rascunhos, publicados, bloqueados), que o `get_catalog_status` devolve como
#: *fact* pelo criterio 9 do bloco. Nao e dinheiro nem stock, e nao tem `sku`.
#:
#: **O `payment_entity` e o `payment_reference` sao o setimo e o oitavo**
#: (KAM-284, forma 7A do KAM-277): a entidade da conta e a referencia de uma
#: cobranca emitida, lidas no COM. O `value` e a cadeia de digitos tal como a
#: base a guarda — a entidade com o zero a esquerda —, e o `fact_id` e o `id` da
#: cobranca. Nao e dinheiro: o valor da mesma cobranca e um `total`. So os
#: produz a leitura do `eventos/encomenda.py`, e so o bloco
#: `referencia_pagamento` do *renderer* os escreve.
#:
#: **O `qty` e o nono** (KAM-426): as unidades de uma linha do carrinho que o COM
#: acabou de calcular, com o `sku` da linha. Produz-o o `propose_cart`, a par do
#: `total`: e o que deixa o resumo dizer a quantidade que o total ja traz dentro.
#:
#: **O `store_line` e o undecimo** (KAM-397): uma linha inteira sobre o ponto de levantamento (a
#: morada, o horario, o contacto publico, a previsao), escrita pela ToolLayer do que a base tem.
#: O `value` e o texto da linha, e so sai igual (`tls/levantamento.py`).
KINDS: Final = (
    "price",
    "stock",
    "total",
    "datetime",
    "quote_price",
    "count",
    "payment_entity",
    "payment_reference",
    "qty",
    "order_number",
    "store_line",
)


class CodigoDesconhecidoError(ValueError):
    """Um codigo fora dos onze do §6.5 e do §6.3.

    Levanta em vez de passar porque o grafo decide **pelo codigo**: um codigo
    que ele nao conheca cai no caminho de omissao, e o caminho de omissao de uma
    violacao nao e o de um estado de negocio.
    """


@dataclass(frozen=True, slots=True)
class ErroDeTool:
    """Um dos onze codigos do §6.5 e do §6.3, com o detalhe para o registo.

    O `detalhe` **nao vai para o cliente** e **nao vai para a `tool_audit`**: a
    tabela guarda o `error_code` e mais nada (§6.4). Vai para o log do servico,
    onde a *allowlist* do `docs/tecnica/08` §7.3 o aceita como campo nomeado.
    """

    codigo: str
    detalhe: str = ""
    #: O porque de dominio, quando o codigo nao chega: hoje so o do ponto de levantamento
    #: (`tls/levantamento.MOTIVOS`). Lista fechada, sem texto livre.
    motivo: str = ""

    def __post_init__(self) -> None:
        if self.codigo not in CODIGOS:
            raise CodigoDesconhecidoError(
                f"{self.codigo!r} nao e um dos onze erros de `docs/tecnica/02` §6.5/§6.3: "
                f"{list(CODIGOS)}"
            )

    @property
    def e_violacao(self) -> bool:
        """Se o §6.5 manda bloquear, alertar e nunca repetir."""
        return self.codigo in VIOLACOES


@dataclass(frozen=True, slots=True)
class Fact:
    """Um numero que veio de uma tool, com a prova de onde veio (ADR-007).

    «O numero e prova, o texto nao»: preco, stock e totais so existem no
    Registo, e o modelo cita-os por `fact_id`. O validador de citacao do
    KAM-032 e quem confronta a resposta gerada com esta lista.

    O `retrieved_at` nao e decoracao: um `stock` de ha dez minutos e um numero
    diferente de um `stock` de agora, e e o que permite a um no decidir se
    volta a perguntar.

    ## O `sku` esta aqui porque o consumidor o declarou

    O KAM-032 escreve nos seus *Detalhes Tecnicos* «dependencia apenas da
    interface `Fact(kind, value_kz|datetime, sku, fact_id, retrieved_at)` de
    KAM-028», e o vinculo `sku`<->preco e metade do que ele faz: sem o campo,
    ele tinha de o inventar — num `dict` de `data`, ou por convencao no
    `fact_id`. E anulavel porque nao faz sentido em todos: um `total` de
    carrinho e de varias linhas e um `datetime` de *slot* nao tem `sku`.

    **O `value` fica `value` e nao `value_kz`**, e a divergencia e deliberada: o
    dicionario §2 manda dinheiro em **unidade menor inteira** (`*_minor`) e
    registou `valor_kz` como variante que substitui. Um campo chamado `value_kz`
    num *fact* de `stock` ou de `datetime` era pior do que impreciso — era o
    nome errado. Quem le um `kind` de dinheiro le unidade menor, e o KAM-032
    normaliza para isso. Esta registado em `docs/dividas-documentais.md`.

    **Um `fact_id` e opaco.** Nao se deriva de um argumento nem do valor: ele
    entra na coluna `fact_ids` da `tool_audit`, e um `fact_id` derivado de texto
    do cliente poe texto do cliente no registo de auditoria — foi medido com
    canarios neste ticket. O que liga o *fact* ao que o produziu e a linha de
    `tool_audit`, nao o nome dele.
    """

    fact_id: str
    kind: str
    value: Any
    retrieved_at: str
    #: O `sku` a que este *fact* pertence, quando pertence a um (KAM-032).
    sku: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(
                f"{self.kind!r} nao e um `kind` do `docs/tecnica/02` §6.2: {list(KINDS)}"
            )
        if not self.fact_id:
            raise ValueError("um `Fact` sem `fact_id` nao se consegue citar (ADR-007)")


@dataclass(frozen=True, slots=True)
class ToolResult:
    """O que `invoke` devolve (§6.1).

    `ok` e `error` sao dois lados da mesma moeda e ha um invariante: ou um, ou o
    outro. Um `ok=True` com `error` e um `ok=False` sem `error` sao a mesma
    classe de resultado ilegivel, e e o mesmo invariante que o `CHECK`
    `tool_audit_erro_tem_codigo` impoe na base.
    """

    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    facts: tuple[Fact, ...] = ()
    error: ErroDeTool | None = None
    #: **Sempre `False` neste ticket.** Quem o poe a `True` e o KAM-029, quando
    #: a chave de idempotencia encontrar um resultado guardado (§6.3).
    idempotent_replay: bool = False

    def __post_init__(self) -> None:
        if self.ok and self.error is not None:
            raise ValueError("um resultado `ok` nao leva erro")
        if not self.ok and self.error is None:
            raise ValueError("um resultado que falhou tem de dizer com que codigo")


def falha(codigo: str, detalhe: str = "", motivo: str = "") -> ToolResult:
    """O resultado de uma recusa. Existe porque se escreve dez vezes."""
    return ToolResult(ok=False, error=ErroDeTool(codigo=codigo, detalhe=detalhe, motivo=motivo))
