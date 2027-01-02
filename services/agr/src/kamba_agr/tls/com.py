"""Os executores das tools de comercio: a TLS a falar com o COM (KAM-178).

O KAM-031 escreveu os **modelos** das cinco tools do Vendedor e deferiu os
**executores**, com a razao escrita: «entregar as cinco `ligadas` com executores
de ensaio punha o `catalogo_do_piloto()` a servir precos inventados a quem o
chamasse em producao», deixando-os «com o credor que **liga o backend**». Este
modulo e esse credor para as que falam com o COM.

## Quatro e nao cinco, e a quinta tem credor

| Tool | Rota | Estado |
|---|---|---|
| `get_price_stock` | `POST /internal/offer-view` | ligada, com *fact* `price` (KAM-331) |
| `propose_cart` | `POST /internal/propose-cart` | ligada, com *fact* `total` |
| `criar_pedido` | `POST /internal/create-order` | ligada |
| `get_order_status` | `POST /internal/get-order` | ligada |
| `search_catalog` | — | nao e daqui: fala com o **IDX**, em `tls/idx.py` (KAM-061) |

O `search_catalog` fala com o **IDX** (§6.2) e nao com o COM: o `idx.candidatos`
vive na base da plataforma (ADR-006), e o executor dele esta em `tls/idx.py`,
ligado pelo KAM-061.

## O `get_price_stock` devolve o *fact* `price` e nao o `stock`

O §6.2 diz que ele «devolve *facts* `price` e `stock`». Ate ao KAM-331 a
`OfferView` (§3.39/§3.40) nao tinha numero nem nome, e este executor nao
devolvia *fact* nenhum: o renderizador so mostra o preco com um *fact* `price`
inteiro para o `sku`, e em staging «quero carregador» deu `stg-carregador - `,
sem nome e sem preco. A emenda 1.172 deu a vista o `nome`, o `precoMinor` (o
`offer_terms.preco_minor`, em cadeia de digitos) e a `currency`.

* **`price`**: so com `precoMinor` em digitos **e** `currency` `AOA`, porque o
  `value` de um *fact* e em centimos de AOA (§3.30, emenda 1.39) e o *fact* nao
  leva moeda. Sem isso — um `sob_consulta`, ou um COM anterior a emenda — nao
  ha *fact*, e o renderizador nao diz numero nenhum, que e o lado seguro.
* **`stock`**: a quantidade livre, `stockQuantidade - stockReservada`, as duas
  em digitos (KAM-334, emenda 1.175). O COM so as manda num `garantido` que
  declarou a quantidade (a revisao `0033`); nos outros modos o numero esta por
  confirmar (§7.3) e vem `null`, e entao nao ha *fact*. O renderizador diz
  «N unidades» com ele (decisao A do fundador, 2026-12-10). O modo continua nos
  dados (`stock_modo`, `disponibilidade`). **Esgotado diz-se em qualquer modo**
  (KAM-390): com a `COM_STOCK_DO_DONO` ligada, o COM manda as quantidades de uma
  oferta sem unidades livres, e o *fact* sai a zero.
* **`nome`**: nos dados, como no `search_catalog`, para o `tools_read` completar
  a oferta que chegou sem ele (a negociacao do KAM-220).

O numero vai **so** no *fact*, e nao nos dados: o preco nunca vai em prompt
(ADR-007), e o que o modelo pode ver e o `preco_display`, que ja era texto.

## O ambito de dados do `get_order_status` e **do executor**

O §6.2 da-lhe «tenant **e** contacto», e o `getOrder` da porta filtra **so por
tenant** — e isso e certo do lado da porta, que serve tambem o dono e o `ops`.
Quem estreita para o contacto e quem chama em nome de um cliente, e e aqui: uma
encomenda de outro contacto do mesmo tenant da **a mesma** resposta que uma que
nao existe (`NOT_FOUND`). Distingui-las era o oraculo que o X-09 procura.

## O transporte e injectavel, e o `httpx` importa-se **dentro** da funcao

A mesma forma do `llm/cliente.py`, e pela mesma razao: importar este modulo nao
custa o `httpx`, e a bateria corre sem rede. O executor e **sincrono** porque e
isso que o `invoke` espera — ele corre o executor numa *thread*
(`asyncio.to_thread`), e um executor assincrono obrigava a camada a saber qual
dos dois recebeu.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Final

from ..aprovacao_da_loja import TEXTOS_AO_CLIENTE, ler_ate
from .erros import (
    NOT_FOUND,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
    Fact,
)
from .especificacoes import ErroDeBackend, Pedido, Resposta
from . import condicoes, entrega
from .levantamento import MOTIVOS, do_carrinho, factos_das_linhas, linhas_do_ponto
from .meios import MOTIVOS_DO_MEIO, meios_de

#: O cabecalho da credencial interna do COM. Dicionario §3.24.
CABECALHO_INTERNO: Final = "x-kamba-interno"

#: O cabecalho do tenant. Dicionario §3.39.
CABECALHO_TENANT: Final = "x-kamba-tenant"

#: O `id` do segredo da credencial no inventario (`ops/secrets-inventory.yaml`).
#:
#: **Nao e o `agr_internal_token`**: uma credencial por servico, porque quem a
#: tem alcanca tudo o que o servico serve. Escrito aqui e no
#: `services/com/src/api/interna.ts`, que e o lado que a verifica — e os dois
#: nomeiam a mesma entrada do inventario, que e o dono.
SEGREDO_DO_COM: Final = "com_internal_token"

#: A variavel com a base da API interna do COM. Sem ela o arranque **nao liga**
#: os executores e as cinco entradas continuam `declaradas` — o que e visivel no
#: `log` de arranque (`ligadas_N_de_11`) e nao em silencio.
VARIAVEL_DA_BASE: Final = "KAMBA_COM_URL"

#: Os codigos que a API interna devolve no corpo e que **sao** erros da TLS.
#:
#: **Sao nove, e sao os nove do `OrdersModule.erro`** (dicionario §3.44) — que e
#: a lista que o COM pode devolver depois do KAM-178, e nao os treze do §3.27. A
#: primeira versao desta nota dizia «os onze do §6.5 mais os dois do §6.3» sobre
#: um conjunto de nove, e isso nao e cosmetico: se algum dia um dos quatro
#: codigos canonicos que faltam (`ENTITLEMENT_DENIED`, `TOOL_NOT_ALLOWED`,
#: `SLOT_TAKEN`, `HOLD_EXPIRED`) vier no corpo, cai em `UPSTREAM_DOWN` e **perde
#: o nome** — e o comentario dizia o contrario. Os quatro nao vem: os dois
#: primeiros sao do passo 2 do `invoke` e os dois ultimos sao do modulo
#: `servicos`, que nao e servido por esta API. Achado da revisao adversarial.
#:
#: O `NOT_IMPLEMENTED` **nao** esta aqui, e por desenho: ele para na API interna
#: do COM, que o traduz para 501 (§3.39), e um 501 cai no ramo do estado — nao no
#: do nome.
_CODIGOS_DA_TLS: Final = frozenset(
    {
        "NOT_FOUND",
        "VALIDATION_ERROR",
        "TENANT_MISMATCH",
        "PRICE_CHANGED",
        "OUT_OF_STOCK",
        "LIMIT_EXCEEDED",
        "INTENT_REUSED_WITH_DIFFERENT_CONTENT",
        "UPSTREAM_TIMEOUT",
        "UPSTREAM_DOWN",
    }
)


#: Os motivos que passam ao grafo. Um que nao se conheca fica de fora, e vale o codigo.
_MOTIVOS: Final = frozenset((*MOTIVOS, *MOTIVOS_DO_MEIO, *entrega.MOTIVOS_DA_ENTREGA))


class RespostaDoCom:
    """O que uma chamada a API interna devolveu: estado e corpo."""

    __slots__ = ("estado", "corpo")

    def __init__(self, estado: int, corpo: Mapping[str, Any]) -> None:
        self.estado = estado
        self.corpo = corpo


#: O transporte: recebe (url, cabecalhos, corpo, timeout_s) e devolve a resposta.
Transporte = Callable[[str, dict[str, str], dict[str, Any], float], RespostaDoCom]


def _transporte_httpx(
    url: str, cabecalhos: dict[str, str], corpo: dict[str, Any], timeout: float
) -> RespostaDoCom:
    """O transporte por omissao. O `httpx` ja esta no fecho desde o KAM-026."""
    import httpx

    try:
        # O COM e interno: nunca pelo `proxy-saida`, seja qual for o `NO_PROXY` (KAM-076).
        resposta = httpx.post(url, headers=cabecalhos, json=corpo, timeout=timeout, trust_env=False)
    except httpx.TimeoutException as excepcao:
        raise TimeoutError(str(excepcao)) from excepcao
    try:
        lido = resposta.json()
    except ValueError:
        lido = {}
    return RespostaDoCom(
        resposta.status_code, lido if isinstance(lido, dict) else {}
    )


@dataclass(frozen=True, slots=True)
class ClienteDoCom:
    """O cliente da API interna do COM. **Nao sabe nada de tools.**

    Separado dos executores de propósito: o que ele faz — pôr os dois
    cabeçalhos, traduzir o corpo de erro para `ErroDeBackend` e nada mais — é o
    mesmo para as quatro tools, e escrevê-lo quatro vezes dava quatro
    oportunidades de esquecer um dos cabeçalhos.
    """

    base: str
    #: A credencial, **lida a cada chamada** e nao guardada.
    #:
    #: E um `callable` e nao uma cadeia por duas razoes, e a segunda e a que
    #: obriga: o `api_interna.py` do AGR ja o faz assim (um `lambda` que le do
    #: cofre), pelo que uma rotacao do cofre chega sem reinicio; e o
    #: catalogo da ToolLayer constroi-se **antes** do `Secrets.arrancar` no
    #: `__main__.py` — ele e a fonte da validacao (1) do §5.2, que corre com o
    #: registo —, pelo que uma cadeia lida no momento da construcao nao existia
    #: ainda. Trocar a ordem do arranque mudava os codigos de saida que o
    #: dicionario §3.26 fixa.
    credencial: Callable[[], str]
    transporte: Transporte = _transporte_httpx

    def chamar(
        self, rota: str, ctx: Any, corpo: Mapping[str, Any], timeout_ms: int
    ) -> Mapping[str, Any]:
        """Uma chamada, com o `ctx` do turno nos cabeçalhos e no corpo.

        **O `tenant_id` vai no cabeçalho e o `actor`/`trace_id` no corpo**, que é
        a forma que o COM exige: o tenant é o que um proxy pode registar sem
        abrir o corpo, e é o que o `lint_arch api-interna` verifica na rota. Nenhum dos
        três vem de texto do cliente — vêm do `ToolContext`, que se constrói do
        estado (§6.1, ADR-015).

        Levanta `ErroDeBackend` com o código canónico do corpo. **Um estado HTTP
        sem código no corpo é `UPSTREAM_DOWN`**: a API interna põe sempre o nome
        lá, pelo que um corpo sem ele é o COM a não responder como o COM.
        """
        url = f"{self.base.rstrip('/')}{rota}"
        cabecalhos = {
            CABECALHO_INTERNO: self.credencial(),
            CABECALHO_TENANT: ctx.tenant_id,
            "content-type": "application/json",
        }
        pedido = {
            # O `actor` é `agente`: quem chama é o grafo, e os quatro `kind` do
            # §3.39 são do lado da porta. Um `sistema` aqui dava a uma chamada de
            # conversa o actor que o §6.2 reserva ao PAY.
            "actor": {"kind": "agente", "id": f"grafo-{ctx.vertical}"},
            # O `traceId` é obrigatório na porta, e o `turn_id` é o fio que liga
            # a intenção à encomenda na reconciliação do §10.3.
            "trace_id": ctx.turn_id,
            **dict(corpo),
        }
        resposta = self.transporte(url, cabecalhos, pedido, timeout_ms / 1000)
        if resposta.estado == 200:
            valor = resposta.corpo.get("valor")
            return valor if isinstance(valor, Mapping) else {}
        codigo = resposta.corpo.get("erro")
        if isinstance(codigo, str) and codigo in _CODIGOS_DA_TLS:
            motivo = resposta.corpo.get("motivo")
            raise ErroDeBackend(
                codigo, f"o COM recusou {rota}", motivo if motivo in _MOTIVOS else ""
            )
        if resposta.estado == 409 and resposta.corpo.get("tipo") == "conflito":
            # **O terceiro caso do `Resultado` chega como 409 e sem código**, e é
            # isso que ele quer dizer: «relê e reavalia». Nenhum dos treze erros
            # do §3.27 o diz — e é precisamente a razão por que o COM não o
            # traduziu para `VALIDATION_ERROR` (KAM-044, KAM-046). Para o grafo,
            # o que resta é repetir o turno com o que ler agora, e o código que
            # o §6.5 manda tratar assim é o `UPSTREAM_TIMEOUT`: um `retry` e
            # depois handoff.
            raise ErroDeBackend(
                UPSTREAM_TIMEOUT,
                f"conflito de CAS em {rota}: relê e reavalia",
                respondeu=True,
            )
        if resposta.estado in (502, 503, 504):
            raise ErroDeBackend(UPSTREAM_DOWN, f"o COM nao respondeu a {rota}")
        raise ErroDeBackend(
            UPSTREAM_DOWN,
            f"resposta inesperada do COM em {rota}: http_{resposta.estado}",
            respondeu=True,
        )


# ------------------------------------------------------------------ executores


def _contador() -> Callable[[], str]:
    """Gera `fact_id` **opacos**, e é por isso que é um contador.

    «Um `fact_id` é opaco. Não se deriva de um argumento nem do valor» (KAM-028):
    ele entra na coluna `fact_ids` da `tool_audit`, e um `fact_id` derivado de
    texto do cliente põe texto do cliente no registo de auditoria.
    """
    estado = {"n": 0}

    def proximo() -> str:
        estado["n"] += 1
        return f"f{estado['n']}"

    return proximo


def _livre(quantidade: object, reservada: object) -> int | None:
    """A quantidade livre, das duas cadeias de digitos da `OfferView`; `None` sem uma delas.

    Um valor que nao seja so digitos ASCII nao vira numero: e o lado seguro, como
    no `precoMinor`. A diferenca nunca e negativa porque o `CHECK` da `0033`
    impede reservar acima da quantidade; se chegasse negativa, nao ha *fact*.
    """
    if not all(isinstance(v, str) and v.isascii() and v.isdigit() for v in (quantidade, reservada)):
        return None
    livre = int(quantidade) - int(reservada)  # type: ignore[arg-type]
    return livre if livre >= 0 else None


def executores_do_com(cliente: ClienteDoCom) -> dict[str, Any]:
    """As quatro tools do Vendedor que falam com o COM.

    Devolve o mapa que o `especificacoes_do_vendedor()` espera, **sem** o
    `search_catalog`: aquele fala com o IDX e o executor é o de `tls/idx.py`
    (KAM-061). Quem junta os dois mapas é o `__main__`.
    """
    proximo_fact = _contador()

    def get_price_stock(pedido: Pedido) -> Resposta:
        """Uma `OfferView` por `sku`, com *facts* `price` e `stock` (ver a nota do módulo)."""
        linhas = []
        facts = []
        for sku in pedido.args.skus:  # type: ignore[attr-defined]
            try:
                vista = cliente.chamar(
                    "/internal/offer-view",
                    pedido.ctx,
                    {"sku": sku},
                    pedido.timeout_ms,
                )
            except ErroDeBackend as erro:
                # **Um `sku` que não existe não recusa a lista inteira**: o
                # `get_price_stock` recebe até vinte e o cliente perguntou por
                # todos. O que se perde é a linha, não a resposta — e um
                # `NOT_FOUND` de um `sku` com os outros a existir é o catálogo a
                # ter mudado, não um pedido inválido.
                if erro.codigo != NOT_FOUND:
                    raise
                continue
            sku_lido = str(vista.get("sku", sku))
            minor = vista.get("precoMinor")
            if (
                isinstance(minor, str)
                and minor.isascii()
                and minor.isdigit()
                and vista.get("currency") == "AOA"
                and vista.get("precoTipo") != "sob_consulta"
            ):
                facts.append(
                    Fact(
                        fact_id=proximo_fact(),
                        kind="price",
                        value=int(minor),
                        retrieved_at=_agora(),
                        sku=sku_lido,
                    )
                )
            livre = _livre(vista.get("stockQuantidade"), vista.get("stockReservada"))
            # KAM-390: esgotado diz-se em qualquer modo. Fora do `garantido` o COM so
            # manda as quantidades de uma oferta esgotada, e um numero positivo
            # continua a nao ser *fact*.
            if livre is not None and (livre == 0 or vista.get("stockModo") == "garantido"):
                facts.append(
                    Fact(
                        fact_id=proximo_fact(),
                        kind="stock",
                        value=livre,
                        retrieved_at=_agora(),
                        sku=sku_lido,
                    )
                )
            linhas.append(
                {
                    "sku": sku_lido,
                    "nome": str(vista.get("nome") or ""),
                    "preco_tipo": str(vista.get("precoTipo", "")),
                    "preco_display": vista.get("precoDisplay"),
                    "stock_modo": str(vista.get("stockModo", "")),
                    "disponibilidade": str(vista.get("disponibilidade", "")),
                    "atualizado_at": str(vista.get("atualizadoAt", "")),
                }
            )
        if not linhas:
            raise ErroDeBackend(NOT_FOUND, "nenhum dos skus esta no catalogo")
        return Resposta(data={"linhas": tuple(linhas)}, facts=tuple(facts))

    def propose_cart(pedido: Pedido) -> Resposta:
        """O total somado no **backend**, com *fact* `total` (ADR-007)."""
        rascunho = _rascunho_de(pedido)
        # KAM-392: o carrinho de varias linhas pede a recusa por linha, pelo mesmo canal do
        # rascunho. Um COM que ainda nao a conheca ignora a chave e recusa o carrinho inteiro.
        por_linha = bool((pedido.rascunho or {}).get("recusa_por_linha"))
        # KAM-397: o mesmo canal pede o ponto de levantamento. Um COM que ainda nao o conheca,
        # ou com a flag dele desligada, nao devolve o `levantamento`, e o carrinho segue como antes.
        com_ponto = bool((pedido.rascunho or {}).get("com_ponto"))
        com_meios = bool((pedido.rascunho or {}).get("com_meios"))  # KAM-400, pela mesma razao
        com_entrega = bool((pedido.rascunho or {}).get("com_opcoes_de_entrega"))  # KAM-395, idem
        com_prazos = bool((pedido.rascunho or {}).get("com_prazos"))  # KAM-398, idem
        com_maximo = bool((pedido.rascunho or {}).get("com_maximo"))  # KAM-682, idem
        corpo = cliente.chamar(
            "/internal/propose-cart",
            pedido.ctx,
            {
                **rascunho,
                **({"recusa_por_linha": True} if por_linha else {}),
                **({"com_ponto": True} if com_ponto else {}),
                **({"com_meios": True} if com_meios else {}),
                **({"com_opcoes_de_entrega": True} if com_entrega else {}),
                **({"com_prazos": True} if com_prazos else {}),
                **({"com_maximo": True} if com_maximo else {}),
                # As linhas do rascunho são a **única** fonte: o `items` dos
                # argumentos já entrou nelas, e passar as duas era o defeito que
                # o `RascunhoDoCarrinho` do COM descreve («um pedido com
                # `rascunho.linhas` de 2 e `itens` de 5 criava uma encomenda de
                # 5 com o `draft_hash` de 2»).
            },
            pedido.timeout_ms,
        )
        total = corpo.get("total_minor")
        if not isinstance(total, str) or not total.isdigit():
            # O total vem como **cadeia de dígitos** porque é `bigint` do outro
            # lado; um `number` em JSON arredonda em silêncio acima de 2^53.
            raise ErroDeBackend(
                UPSTREAM_DOWN, "o COM devolveu um total que nao e inteiro"
            )
        lido_em = str(corpo.get("retrieved_at") or _agora())
        recusadas = _recusadas_de(corpo) if por_linha else ()
        fora = {sku for sku, _qty, _erro in recusadas}
        somadas = [linha for linha in rascunho["linhas"] if linha["sku"] not in fora]
        lido = corpo.get("levantamento") if com_ponto else None
        ponto, linhas_do_levantamento = (
            do_carrinho(lido, proximo=proximo_fact, lido_em=lido_em, agora=datetime.now(timezone.utc))
            if isinstance(lido, Mapping)
            else (None, ())
        )
        partes, linhas_do_resumo = (
            condicoes.do_carrinho(corpo, proximo=proximo_fact, lido_em=lido_em)
            if com_prazos or com_entrega
            else ({}, ())
        )
        do_maximo = factos_das_linhas(condicoes.linhas_do_maximo(corpo) if com_maximo else (), proximo_fact, lido_em)
        acima = {"linha": do_maximo[0].fact_id, "pela_entrega": condicoes.cabia_sem_a_entrega(corpo)} if do_maximo else None
        try:
            da_entrega = (
                entrega.do_carrinho(corpo, proximo=proximo_fact, lido_em=lido_em) if com_entrega else None
            )
        except (KeyError, TypeError, ValueError) as erro:
            raise ErroDeBackend(UPSTREAM_DOWN, "o COM devolveu uma entrega que nao se le") from erro
        return Resposta(
            data={
                "cart_id": str(corpo.get("cart_id", "")),
                "items": tuple(
                    (linha["sku"], linha["qty"]) for linha in somadas
                ),
                **({"recusadas": recusadas} if por_linha else {}),
                **({"levantamento": ponto} if ponto is not None else {}),
                **({"entrega": da_entrega[0]} if da_entrega is not None else {}),
                **({"meios": meios_de(corpo["meios"])} if com_meios and "meios" in corpo else {}),
                **partes,
                **({"acima_do_maximo": acima} if acima else {}),
                "exige_confirmacao_do_dono": bool(
                    corpo.get("exige_confirmacao_do_dono")
                ),
            },
            # **O `Fact` constroi-se aqui e nunca no COM** (ADR-007, e o
            # `cart.ts` escreve-o do outro lado): o COM devolve o número e a
            # proveniência, e quem o embrulha é a ToolLayer, que é dona da forma.
            facts=(
                Fact(
                    fact_id=proximo_fact(),
                    kind="total",
                    value=int(total),
                    retrieved_at=lido_em,
                ),
                # KAM-426: as unidades de cada linha **que o COM somou**, para o
                # resumo as dizer. Sao as do rascunho que seguiu no corpo, e o
                # `total` de cima e o delas.
                *(
                    Fact(
                        fact_id=proximo_fact(),
                        kind="qty",
                        value=int(linha["qty"]),
                        retrieved_at=lido_em,
                        sku=str(linha["sku"]),
                    )
                    for linha in somadas
                ),
                # KAM-392: o preco unitario de cada linha, para o resumo o dizer. So o do
                # catalogo: o de uma cotacao e um `quote_price`, e esse nao se cita aqui.
                *(
                    Fact(
                        fact_id=proximo_fact(),
                        kind="price",
                        value=int(linha["precoMinor"]),
                        retrieved_at=lido_em,
                        sku=str(linha["sku"]),
                    )
                    for linha in (corpo.get("linhas") or () if por_linha else ())
                    if linha.get("origemPreco") == "offer_terms"
                    and str(linha.get("precoMinor", "")).isdigit()
                ),
                *linhas_do_levantamento,
                *(da_entrega[1] if da_entrega is not None else ()),
                *linhas_do_resumo,
                *do_maximo,
            ),
        )

    def criar_pedido(pedido: Pedido) -> Resposta:
        """A *saga* do §6.3, idempotente pela `intent_key` que o COM deriva."""
        rascunho = _rascunho_de(pedido)
        total = rascunho.pop("total_esperado_minor", None)
        if total is None:
            raise ErroDeBackend(
                VALIDATION_ERROR,
                "o rascunho nao traz o total que o cliente confirmou",
            )
        corpo = cliente.chamar(
            "/internal/create-order",
            pedido.ctx,
            {
                **rascunho,
                "total_esperado_minor": str(total),
                "cart_id": pedido.args.cart_id,  # type: ignore[attr-defined]
            },
            pedido.timeout_ms,
        )
        ponto = corpo.get("levantamento")
        # KAM-432: ate quando a loja diz se aceita o pedido. So vem se ele espera por ela.
        ate = ler_ate(corpo.get("aprovacaoAte"))
        linhas = (
            linhas_do_ponto(ponto, datetime.now(timezone.utc), com_contacto=True)
            if isinstance(ponto, Mapping)
            else ()
        )
        if ate is not None:
            # As instrucoes de pagamento, que costumam trazer o numero, so chegam depois da resposta.
            linhas = (f"Pedido: {corpo.get('numeroPublico', '')}", TEXTOS_AO_CLIENTE["ate"].format(ate=ate), *linhas)
        return Resposta(
            facts=factos_das_linhas(linhas, proximo_fact, _agora()),
            data={
                # KAM-397: tambem nos dados, que sao o que a `tool_idempotency` guarda. Uma
                # repeticao do turno volta sem *facts*, e a confirmacao perdia a morada.
                **({"linhas_do_ponto": linhas} if linhas else {}),
                "order_id": str(corpo.get("orderId", "")),
                "numero_publico": str(corpo.get("numeroPublico", "")),
                "estado": str(corpo.get("estado", "")),
                # **O `repeticao` do COM é o `idempotent_replay` da TLS**, e os
                # dois nomes são o mesmo facto visto dos dois lados: «esta
                # resposta repete uma criação anterior».
                "idempotent_replay": bool(corpo.get("repeticao")),
                # KAM-361: com a confirmacao do dono por fazer, o `pay` nao emite
                # cobranca, e o `compose` nao anuncia as instrucoes de pagamento.
                "confirmacao_dono": str(corpo.get("confirmacaoDono", "")),
                **({"espera_pela_loja": True} if ate is not None else {}),
                "total_minor": str(corpo.get("totalMinor", "")),
                # KAM-400: o da encomenda, que numa repeticao pode nao ser o deste toque.
                **({"meio_pagamento": meio} if (meio := corpo.get("meioPagamento")) else {}),
            }
        )

    def get_order_status(pedido: Pedido) -> Resposta:
        """O estado de uma encomenda **do próprio contacto** (§6.2)."""
        corpo = cliente.chamar(
            "/internal/get-order",
            pedido.ctx,
            {"order_id": pedido.args.order_id},  # type: ignore[attr-defined]
            pedido.timeout_ms,
        )
        if str(corpo.get("contactId", "")) != pedido.ctx.contact_id:
            # A mesma resposta que um `order_id` que não existe. Ver a nota do
            # módulo.
            raise ErroDeBackend(
                NOT_FOUND, "encomenda inexistente ou de outro contacto"
            )
        return Resposta(
            data={
                "order_id": str(corpo.get("orderId", "")),
                "numero_publico": str(corpo.get("numeroPublico", "")),
                "estado": str(corpo.get("estado", "")),
                # KAM-406: a preparacao, a parte do estado. So vem quando ja comecou.
                **(
                    {"preparacao": corpo["preparacao"]}
                    if isinstance(corpo.get("preparacao"), str)
                    else {}
                ),
                # KAM-408: a entrega, tambem a parte. Uma encomenda em numerario sai por pagar.
                **(
                    {"entrega": corpo["entregaEstado"]}
                    if isinstance(corpo.get("entregaEstado"), str)
                    else {}
                ),
            }
        )

    return {
        "get_price_stock": get_price_stock,
        "propose_cart": propose_cart,
        "criar_pedido": criar_pedido,
        "get_order_status": get_order_status,
    }


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _recusadas_de(corpo: Mapping[str, Any]) -> tuple[tuple[str, int, str], ...]:
    """As linhas que o COM deixou de fora: `(sku, qty, erro)` (KAM-392)."""
    return tuple(
        (str(linha["sku"]), int(linha["qty"]), str(linha["erro"]))
        for linha in corpo.get("recusadas") or ()
    )


def _rascunho_de(pedido: Pedido) -> dict[str, Any]:
    """O rascunho do §6.3, validado. **Levanta se faltar.**

    Um executor sem rascunho é um defeito de montagem do grafo e não uma recusa
    de domínio — mas sai como `VALIDATION_ERROR` e não como excepção, pela razão
    do `erros.py`: «os onze são respostas previstas e o grafo decide sobre elas».
    Uma excepção aqui fazia o turno falhar com 500 em vez de o `compose` dizer
    que não conseguiu.
    """
    rascunho = pedido.rascunho
    if not isinstance(rascunho, Mapping):
        raise ErroDeBackend(
            VALIDATION_ERROR, "a invocacao nao traz o rascunho do §6.3"
        )
    linhas = rascunho.get("linhas")
    if (
        not isinstance(rascunho.get("draft_id"), str)
        or not rascunho["draft_id"]
        or not isinstance(rascunho.get("draft_version"), int)
        or rascunho["draft_version"] < 1
        or not isinstance(linhas, (list, tuple))
        or not linhas
    ):
        raise ErroDeBackend(
            VALIDATION_ERROR, "o rascunho do §6.3 nao tem identidade utilizavel"
        )
    saida: dict[str, Any] = {
        "contact_id": pedido.ctx.contact_id,
        "draft_id": rascunho["draft_id"],
        "draft_version": rascunho["draft_version"],
        "entrega_modo": str(rascunho.get("entrega_modo") or entrega.LEVANTAMENTO),
        "linhas": [
            {"sku": str(linha["sku"]), "qty": int(linha["qty"])} for linha in linhas
        ],
    }
    if rascunho.get("levantamento_ponto_id"):
        saida["levantamento_ponto_id"] = str(rascunho["levantamento_ponto_id"])
    # KAM-395. A zona e a taxa aceite; a morada so segue ao criar.
    for campo in ("entrega_zona_id", "morada_id"):
        if rascunho.get(campo):
            saida[campo] = str(rascunho[campo])
    if rascunho.get("entrega_zona_id") and rascunho.get("entrega_esperada_minor") is not None:
        saida["entrega_esperada_minor"] = str(int(rascunho["entrega_esperada_minor"]))
    if rascunho.get("meio_pagamento"):
        saida["meio_pagamento"] = str(rascunho["meio_pagamento"])  # KAM-400
    if "total_esperado_minor" in rascunho:
        saida["total_esperado_minor"] = int(rascunho["total_esperado_minor"])
    return saida


__all__ = [
    "CABECALHO_INTERNO",
    "CABECALHO_TENANT",
    "ClienteDoCom",
    "RespostaDoCom",
    "SEGREDO_DO_COM",
    "Transporte",
    "VARIAVEL_DA_BASE",
    "executores_do_com",
]