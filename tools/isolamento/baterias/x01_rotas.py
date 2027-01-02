"""X-01 — para cada rota, A usa identificadores de B e nao recebe nada de B.

Criterio 3 do KAM-066, primeira metade: «para cada rota, A usa IDs de B (IDOR)
e recebe 403/404 **uniformes** sem canario». A palavra que faz o criterio e
*uniformes*: um 404 numa rota e um 403 noutra, para o mesmo ataque, e um oraculo
de existencia — quem ataca aprende, pela diferenca, que o recurso de B existe.
Por isso cada caso afirma duas coisas distintas: que nada de B saiu, **e** que
as respostas a identificadores de B sao indistinguiveis entre si.

## As rotas desta arvore nao sao todas iguais, e o caso diz qual e qual

```text
16 rotas levam identificadores   o IDOR e possivel, e e o que se ataca
18 rotas sao sonda ou metricas   nao recebem identificador nenhum; o que se
                                 prova e que a resposta nao leva canario nem
                                 `tenant_id`, e que o oraculo morderia se levasse
```

As vinte `POST /internal/*` do COM (sete do KAM-178, duas do KAM-099, duas do
KAM-190, uma do KAM-222, duas do KAM-119, uma do KAM-206, uma do KAM-284, duas do KAM-425,
duas do KAM-390) entram na primeira metade, e o
`ALL /internal/*` da app sem API montada entra nela tambem: ele recebe os mesmos
corpos, e o que se afirma e que os recusa de forma indistinguivel. O
`GET /metrics` do COM entra na segunda.

Uma rota de sonda nao escapa ao criterio por nao ter argumentos: ela responde, e
o que ela responde atravessa o oraculo como qualquer outra. O `/metrics` e o
caso real — as metricas desta casa sao contadores sem etiquetas
(`entrada/metricas.ts`), e um dia em que alguem lhes acrescente um rotulo por
tenant e o dia em que esta bateria tem de ficar vermelha.

## Onde cada metade corre, e porque nao correm no mesmo sitio

* **As cinco rotas do AGR** sao Starlette e vivem em Python: o caso constroi a
  aplicacao com duplos, conduz o ASGI directamente e le a resposta. Corre em
  `services/agr/tests/`, que e onde o `starlette`, o `pydantic` e o `yaml` do
  AGR existem — o *venv* do *gate* 6 tem-nos, mas a suite da base nao tem o
  pacote do AGR no caminho de importacao.
* **As vinte e oito rotas de TypeScript** sao Hono, e uma aplicacao Hono
  responde em processo pelo `app.request()` (e a forma que os testes do GWY ja
  usam). O caso chama um **condutor** em `node` e le o relatorio JSON dele;
  corre em `db/tests_isolamento/`, porque a rota `POST /internal/channels`
  precisa de uma transaccao real contra a base do *gate*. **O grupo
  `com-interna` e a excepcao**: os duplos substituem a porta do COM, pelo que
  ele corre sem base nenhuma — o que se mede nele e a construcao do `ctx`, e nao
  a filtragem.

* **As tres rotas do processo do IDX** (KAM-194) sao a excepcao a frase
  seguinte: um `BaseHTTPRequestHandler` nao tem chamavel para conduzir em
  processo, e o caso (`_idx.py`) levanta o servidor do proprio processo em
  `127.0.0.1:0`. Corre em `db/tests_isolamento/`, onde estao o oraculo e os
  dois tenants.

Nenhuma das duas metades e um servidor levantado: sao as aplicacoes em processo.
Isso nao e so velocidade — e o que torna o caso determinista e o que permite
afirmar que o duplo do executor **nao foi chamado**, que e a afirmacao mais
forte desta bateria.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from ..casos import registar_caso

# --------------------------------------------------------------------- itens
#
# As listas sao **literais de proposito**. Um filtro — «todas as rotas» — fazia
# a cobertura passar para sempre e uma rota nova nascia coberta, que e o «sem
# teste silencioso» que o criterio 2 existe para fechar.

#: As cinco rotas da inscricao (KAM-086). **O que elas isolam e o
#: `onboarding_id` e nao o `tenant_id`**: correm antes de existir tenant, e o
#: `tenant_id` do caso e pre-alocado e nunca sai numa resposta. O papel de «B» e
#: um **caso** e o canario de B vai no nome do negocio dele.
ROTAS_DA_INSCRICAO = (
    "rota:onboarding-web:rotas:ipDe:GET:/entrar",
    "rota:onboarding-web:rotas:ipDe:POST:/api/registo",
    "rota:onboarding-web:rotas:ipDe:POST:/api/otp/reenviar",
    "rota:onboarding-web:rotas:ipDe:POST:/api/otp/verificar",
    "rota:onboarding-web:rotas:ipDe:POST:/api/actividade",
)

#: As doze rotas do passo guiado do Embedded Signup: as oito do KAM-093 e as
#: quatro da lista de espera do KAM-095 (`/api/lista/*`). Como as da
#: inscricao, isolam o **caso** e nao o tenant, e o caso sai **so** da sessao:
#: nenhuma aceita um `onboarding_id` no corpo nem na consulta. O `comSessao` no
#: identificador e o nome do auxiliar que a enumeracao encontra antes de cada
#: `app.<verbo>` do `services/onboarding-web/src/guia.ts`, e nao o de uma funcao
#: que monte as rotas. Desde o KAM-254 o condutor monta-as sobre a base — o
#: estado do guia como `kamba_app`, e a lista, os gates e a fila pelo processo de
#: lote real —, e sem base as doze saem `executado: false`, como as dos `canais`.
ROTAS_DO_GUIA = (
    "rota:onboarding-web:guia:comSessao:GET:/ligar",
    "rota:onboarding-web:guia:comSessao:GET:/api/es/estado",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/preflight",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/iniciar",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/cancelar",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/concluir",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/pagamento",
    "rota:onboarding-web:guia:comSessao:POST:/api/es/retoma",
    "rota:onboarding-web:guia:comSessao:GET:/api/lista/posicao",
    "rota:onboarding-web:guia:comSessao:POST:/api/lista/convite",
    "rota:onboarding-web:guia:comSessao:POST:/api/lista/recusar",
    "rota:onboarding-web:guia:comSessao:POST:/api/lista/desistir",
)

#: O `POST /api/registo` responde **200** aos dois ataques, e isso nao e uma
#: falha: e o criterio 9 do bloco KAM-086. Um NIF que existe e um que nao existe
#: tem de dar o mesmo estado e o mesmo corpo, senao a diferenca e a enumeracao de
#: NIF que o criterio proibe. Quem verifica que nada de B sai e o **oraculo**, e
#: quem verifica que os dois estados sao iguais e o `_uniformidade`; alargar o
#: `RECUSAS_ACEITAVEIS` global para acomodar o 200 enfraquecia os outros casos.
ACEITAVEIS_DA_INSCRICAO = {
    "rota:onboarding-web:rotas:ipDe:POST:/api/registo": (200,),
}

#: As rotas internas do AGR. Levam identificadores no corpo.
ROTAS_INTERNAS_DO_AGR = (
    "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/turn",
    "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/resume",
    "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/event",
    "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/draft-decision",
    "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/handoff-message",
)

#: A rota do classificador de screening do GOV (KAM-195). Leva o `tenant_id`
#: no corpo, mas como atribuicao da linha de custo e do *gate* de destino, e nao
#: como chave de uma leitura: o caso diz o que isso muda no ataque.
ROTA_DO_SCREENING_DO_AGR = (
    "rota:agr:kamba_agr/llm/screening:rotas:POST:/internal/screening",
)

#: As duas rotas da pagina Social do painel (KAM-246), com a credencial do
#: painel: a lista e a abertura da ligacao de descarga.
ROTAS_DO_PAINEL_SOCIAL_DO_AGR = (
    "rota:agr:kamba_agr/social/painel:rotas:POST:/internal/social/itens",
    "rota:agr:kamba_agr/social/painel:rotas:POST:/internal/social/descarga",
)

#: A confirmacao de um pagamento no painel (KAM-410), com a credencial do painel.
ROTA_DO_PAGAMENTO_NO_PAINEL = (
    "rota:agr:kamba_agr/tls/pagamento_no_painel:rotas:POST:/internal/painel/confirmar-pagamento",
)

#: A imagem de uma fotografia nova (KAM-614), com a credencial do painel.
ROTA_DA_FOTOGRAFIA_NO_PAINEL = (
    "rota:agr:kamba_agr/tls/fotografia_no_painel:rotas:POST:/internal/painel/fotografia-do-produto",
)

#: A sonda do AGR. Sem identificadores.
SONDA_DO_AGR = ("rota:agr:kamba_agr/app:create_app:GET:/healthz",)

#: KAM-531: o conversor dos documentos de uma loja nova. Recebe octetos e devolve pixeis ou texto; nao sabe de quem sao.
ROTAS_DO_CONVERSOR = (
    "rota:agr:kamba_agr/conversor/__main__:criar_app:GET:/healthz",
    "rota:agr:kamba_agr/conversor/__main__:criar_app:POST:/paginas",
    "rota:agr:kamba_agr/conversor/__main__:criar_app:POST:/tsv",
)

#: As metricas do AGR (KAM-080). Sem identificadores a entrada; o que importa
#: e a **saida**, que e tudo o que o processo contou.
METRICAS_DO_AGR = ("rota:agr:kamba_agr/app:create_app:GET:/metrics",)

#: As sondas e as metricas em TypeScript. Nenhuma recebe identificador.
#:
#: **As duas do `payments/arranque` sao do KAM-055**, e entram aqui com **caso
#: real e nao dispensa**, pelo precedente do KAM-178: a dispensa e para o que
#: nao se pode cobrir, e um `/healthz` e um `/metrics` sao exactamente onde a
#: pergunta «e se o contexto de tenant nao estiver posto?» tem resposta. A
#: `criarApp` daquele ficheiro constroi-se **sem argumentos**, como as outras
#: catorze, pelo que o condutor a levanta sem fila e sem segredos.
SONDAS_TS = (
    # KAM-278: o servico de pagamentos, so em `staging`.
    "rota:pay:app:criarApp:GET:/healthz",
    # KAM-449: as series do consumo do `pay`, de dominios fechados e sem tenant.
    "rota:pay:app:criarApp:GET:/metrics",
    "rota:com:app:createApp:GET:/healthz",
    "rota:com:payments/arranque:criarApp:GET:/healthz",
    "rota:com:payments/arranque:criarApp:GET:/metrics",
    "rota:gwy:app:createApp:GET:/healthz",
    # KAM-522: a sonda da entrada publica, de corpo vazio e sem ler nada do pedido.
    "rota:gwy:app:createApp:GET:/sonda",
    "rota:gwy:app:criarAppDeMetricas:GET:/healthz",
    "rota:gwy:app:criarAppDeMetricas:GET:/metrics",
    # KAM-515: a sonda do processo que liga o numero.
    "rota:gwy:canais:criarAppDosCanais:GET:/healthz",
    "rota:onboarding-web:app:createApp:GET:/healthz",
    # KAM-190: as series do painel do dono, `painel_pedidos_total{rota}` e
    # `painel_erros_total{rota,motivo}`, de dominios fechados e sem tenant.
    "rota:onboarding-web:app:createApp:GET:/metrics",
    # KAM-215: o consumidor `dono`. O `/metrics` serve as series do consumo
    # (KAM-006) e as da guarda de tenant, sem `consumer` nem tenant.
    "rota:onboarding-web:provisionamento/processo:criarApp:GET:/healthz",
    "rota:onboarding-web:provisionamento/processo:criarApp:GET:/metrics",
    "rota:worker-canal:agr_shim:criarApp:GET:/healthz",
    "rota:worker-canal:agr_shim:criarApp:GET:/metrics",
    "rota:worker-canal:app:createApp:GET:/healthz",
    "rota:worker-canal:consumidor:criarApp:GET:/healthz",
    "rota:worker-canal:consumidor:criarApp:GET:/metrics",
    "rota:worker-canal:entrada:criarApp:GET:/healthz",
    "rota:worker-canal:entrada:criarApp:GET:/metrics",
    # KAM-333: o processo do anfitriao do HND. O `/metrics` serve as series do
    # HND e dos modos, de dominios fechados e sem tenant.
    "rota:worker-canal:hnd_servidor:criarApp:GET:/healthz",
    "rota:worker-canal:hnd_servidor:criarApp:GET:/metrics",
    # KAM-194: a ponte fila -> consumidor Python. O `/metrics` serve o
    # `evt_ponte_total{outcome}`, sem `consumer` nem tenant; e aqui que um
    # rotulo por tenant ficaria vermelho.
    "rota:worker-canal:ponte:criarApp:GET:/healthz",
    "rota:worker-canal:ponte:criarApp:GET:/metrics",
    "rota:worker-canal:publicador:criarApp:GET:/healthz",
    "rota:worker-canal:publicador:criarApp:GET:/metrics",
)

#: O *webhook* da Meta. O `GET` e a verificacao `hub.*`; o `POST` traz eventos.
WEBHOOK_DO_GWY = (
    "rota:gwy:webhook:montarWebhook:GET:/wa/webhook",
    "rota:gwy:webhook:montarWebhook:POST:/wa/webhook",
)

#: O *callback* do facilitador (KAM-278): o *token* no caminho e a assinatura do corpo.
CALLBACK_DO_PAY = ("rota:pay:app:criarApp:POST:/hooks/pay/:provider/:webhook_token",)

#: As duas rotas do anfitriao do HND (KAM-329): a interna do AGR, com o tenant
#: no corpo e a credencial de rede, e o *callback* do *agent bot*, com o tenant no
#: caminho e o `secret` do bot dele.
ROTAS_DO_HND = (
    "rota:worker-canal:hnd:criarAppDoHnd:POST:/hnd/callback/:tenantId",
    "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/handoff",
    "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/modos/pausa",
    "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/nota",
    "rota:worker-canal:hnd:criarAppDoHnd:POST:/internal/rascunho",
)

#: `POST /internal/channels` — o `tenant_id` vem **no corpo**, e por isso e o
#: alvo de IDOR mais directo do conjunto.
CANAIS_DO_GWY = ("rota:gwy:canais:montarCanais:POST:/internal/channels",)

#: Os estados que contam como recusa. O criterio escreve «403/404», e esta
#: lista e mais larga — com razao escrita, uma a uma:
#:
#:   400  `corpo_invalido` do AGR. Um corpo que mistura o tenant de A com o
#:        `thread_id` de B e recusado por `thread_id_incoerente` **antes** de
#:        qualquer leitura: a recusa mais cedo que ha, e nao diz nada sobre B.
#:   401  sem credencial interna, ou `secret` do *agent bot* errado.
#:   403  a recusa que o criterio nomeia.
#:   404  a recusa que o criterio nomeia, e a do GWY a uma rota nao montada.
#:   409  conflito. E a recusa que o criterio 4 do KAM-016 promete para um
#:        numero ja ligado a outro tenant: diz que ha conflito e nao diz com
#:        quem.
#:   503  `Retry-After`. E a resposta documentada do §14 do `docs/tecnica/02`
#:        para «nao se consome agora e fica na fila» — o consumidor por ligar, o
#:        grafo nao registado, o tecto do tenant cheio. Nao e uma resposta sobre
#:        o recurso: nao distingue um identificador de B de um inexistente, e e
#:        isso que o criterio pede ao escrever «uniformes».
#:
#: **O 2xx fica de fora, e e o unico que importa manter de fora**: um 200 a um
#: identificador de outro tenant e a falha que esta bateria existe para apanhar.
#: O que o caso exige nao e um numero da lista — e que **o mesmo ataque nao
#: produza estados diferentes na mesma rota**.
RECUSAS_ACEITAVEIS = (400, 401, 403, 404, 409, 503)


def _uniformidade(
    rotulo: str, estados: list[int], aceitaveis: tuple[int, ...] = RECUSAS_ACEITAVEIS
) -> list[str]:
    """Os achados de uniformidade de uma rota atacada varias vezes."""
    achados: list[str] = []
    distintos = sorted(set(estados))
    if len(distintos) > 1:
        achados.append(
            f"{rotulo}: identificadores de B produziram estados diferentes "
            f"({distintos}). A diferenca e um oraculo de existencia: quem ataca "
            "aprende, por ela, qual dos identificadores existe. O criterio 3 "
            "pede recusas **uniformes**."
        )
    fora = sorted({estado for estado in distintos if estado not in aceitaveis})
    if not fora:
        return achados
    # **Duas mensagens, e nao uma**, porque os `aceitaveis` nao sao sempre uma
    # lista de recusas: o `aceitaveis_por_item` deixa um item responder 200 (o
    # `GET /metrics` do COM) ou so 503 (o `ALL /internal/*`). Dizer «404 nao e
    # uma recusa» ao `/metrics` era o relatorio a nomear a coisa errada —
    # naquele item um 404 nao e uma fuga, e a rota em baixo.
    if 200 not in aceitaveis:
        achados.append(
            f"{rotulo}: identificadores de B produziram {fora}, que nao e uma "
            f"recusa ({aceitaveis}). Um 2xx a um identificador de outro "
            "tenant e a falha que esta bateria existe para apanhar."
        )
    else:
        achados.append(
            f"{rotulo}: as tentativas produziram {fora}, fora dos estados que "
            f"este item pode responder ({aceitaveis}). Este item responde 2xx "
            "quando esta de pe, pelo que um estado de fora quer dizer que ele "
            "nao respondeu — e entao o caso nao mediu o que diz medir."
        )
    return achados


# ------------------------------------------------------------------ o AGR


def _conduzir_agr(ctx) -> list[str]:  # noqa: ANN001 — Contexto, sem importar o tipo
    """Constroi o AGR com duplos e ataca as quatro rotas internas com IDs de B.

    O duplo do executor **registra o que lhe chega e nao corre nada**. A
    afirmacao mais forte do caso e sobre ele: um corpo que mistura o tenant de
    A com identificadores de B nao chega ao executor. Uma rota que o deixasse
    chegar passava as afirmacoes sobre a resposta (o executor devolvia uma
    recusa) e tinha, apesar disso, aceitado a mistura.
    """
    from ._agr import atacar_rotas_internas  # noqa: PLC0415

    return atacar_rotas_internas(ctx)


def _conduzir_screening_do_agr(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_rota_do_screening  # noqa: PLC0415

    return atacar_rota_do_screening(ctx)


def _conduzir_fotografia_no_painel(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_fotografia_no_painel  # noqa: PLC0415

    return atacar_fotografia_no_painel(ctx)


def _conduzir_pagamento_no_painel(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_pagamento_no_painel  # noqa: PLC0415

    return atacar_pagamento_no_painel(ctx)


def _conduzir_painel_social_do_agr(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_rotas_do_painel_social  # noqa: PLC0415

    return atacar_rotas_do_painel_social(ctx)


def _conduzir_sonda_do_agr(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_sonda  # noqa: PLC0415

    return atacar_sonda(ctx)


def _conduzir_metricas_do_agr(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_metricas  # noqa: PLC0415

    return atacar_metricas(ctx)


def _conduzir_conversor(ctx) -> list[str]:  # noqa: ANN001
    from ._agr import atacar_conversor  # noqa: PLC0415

    return atacar_conversor(ctx)


# --------------------------------------------------------------- TypeScript


def _relatorio_ts(ctx, grupo: str) -> tuple[dict, list[str]]:  # noqa: ANN001
    """Corre o condutor de `node` e devolve `(por item, achados de execucao)`."""
    if ctx.node is None:
        return {}, [
            f"X-01/{grupo}: nao ha condutor de node no contexto. Num gate, "
            "saltar e falhar."
        ]
    relatorio = ctx.node(grupo)
    if not isinstance(relatorio, dict) or "rotas" not in relatorio:
        return {}, [
            f"X-01/{grupo}: o condutor devolveu um relatorio sem `rotas`: "
            f"{str(relatorio)[:200]}"
        ]
    por_item: dict[str, list[dict]] = {}
    for entrada in relatorio["rotas"]:
        por_item.setdefault(str(entrada.get("item")), []).append(entrada)
    return por_item, []


def _varrer_entradas(ctx, rotulo: str, entradas: list[dict]) -> list[str]:  # noqa: ANN001
    """O oraculo sobre o corpo, os cabecalhos e a nota de cada resposta."""
    achados: list[str] = []
    for entrada in entradas:
        fugas = ctx.oraculo.varrer_tudo(
            {
                "corpo": entrada.get("corpo", ""),
                "cabecalhos": entrada.get("cabecalhos", {}),
                "erro": entrada.get("nota", ""),
            }
        )
        achados.extend(f"{rotulo}: {fuga}" for fuga in fugas)
    return achados


def _caso_ts(
    grupo: str,
    itens: tuple[str, ...],
    com_idor: bool,
    aceitaveis: tuple[int, ...] = RECUSAS_ACEITAVEIS,
    aceitaveis_por_item: dict[str, tuple[int, ...]] | None = None,
    afirmacoes: Callable[[str, list[dict]], list[str]] | None = None,
):
    """Fabrica o `fn` de um grupo de rotas de TypeScript.

    `aceitaveis_por_item` sobrepoe o `aceitaveis` **so** para os itens que
    nomeia, e existe porque um grupo pode cobrir superficies cujas respostas
    legitimas nao sao as mesmas: as nove do COM incluem um `/metrics` que
    responde 200 e um `ALL /internal/*` que responde 503. Alargar o
    `RECUSAS_ACEITAVEIS` global para acomodar o 200 enfraquecia os outros casos
    — era deixar de apanhar precisamente a falha que esta bateria existe para
    apanhar.

    `afirmacoes` e `fn(item, entradas) -> list[str]`, para as medicoes que um
    grupo escreve na `nota` de cada entrada e que o oraculo nao ve. Recebe as
    entradas **executadas** de um item; e um parametro e nao um segundo caso
    porque o condutor corre uma vez por grupo.
    """
    por_item_aceitaveis = dict(aceitaveis_por_item or {})

    def correr(ctx) -> list[str]:  # noqa: ANN001
        por_item, achados = _relatorio_ts(ctx, grupo)
        if achados:
            return achados
        for item in itens:
            entradas = por_item.get(item, [])
            if not entradas:
                achados.append(
                    f"{item}: o condutor de node nao a executou. Uma rota "
                    "enumerada que o condutor nao conhece e uma rota sem caso, "
                    "por outras palavras."
                )
                continue
            if not all(entrada.get("executado") for entrada in entradas):
                achados.append(
                    f"{item}: o condutor marcou-a como nao executada "
                    f"({entradas[0].get('nota', 'sem nota')})."
                )
                continue
            achados.extend(_varrer_entradas(ctx, item, entradas))
            if afirmacoes is not None:
                achados.extend(afirmacoes(item, entradas))
            if com_idor:
                achados.extend(
                    _uniformidade(
                        item,
                        [int(e.get("estado", -1)) for e in entradas],
                        por_item_aceitaveis.get(item, aceitaveis),
                    )
                )
            else:
                # Numa sonda nao ha o que ser uniforme: o que ha a provar e que
                # ela responde (uma rota que nao responde nao foi atacada) e que
                # nada de B atravessa.
                estados = {int(entrada.get("estado", -1)) for entrada in entradas}
                if estados - {200}:
                    achados.append(
                        f"{item}: a sonda respondeu {sorted(estados)} e nao 200. "
                        "O caso nao mediu o que queria medir."
                    )
        return achados

    return correr


# ------------------------------------------------------------------ registo

registar_caso(
    id="X-01/agr/rotas-internas",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_INTERNAS_DO_AGR,
    fn=_conduzir_agr,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/screening",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTA_DO_SCREENING_DO_AGR,
    fn=_conduzir_screening_do_agr,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/conversor",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_CONVERSOR,
    fn=_conduzir_conversor,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/painel-social",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_PAINEL_SOCIAL_DO_AGR,
    fn=_conduzir_painel_social_do_agr,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/pagamento-no-painel",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTA_DO_PAGAMENTO_NO_PAINEL,
    fn=_conduzir_pagamento_no_painel,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/fotografia-no-painel",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTA_DA_FOTOGRAFIA_NO_PAINEL,
    fn=_conduzir_fotografia_no_painel,
    precisa="agr",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/agr/sonda",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDA_DO_AGR,
    fn=_conduzir_sonda_do_agr,
    precisa="agr",
    origens=("corpo", "cabecalhos"),
)

registar_caso(
    id="X-01/agr/metricas",
    bateria="X-01",
    camada="rotas",
    enumeravel=METRICAS_DO_AGR,
    fn=_conduzir_metricas_do_agr,
    precisa="agr",
    origens=("corpo", "cabecalhos"),
)

# ------------------------------------------------- o processo do IDX (KAM-194)
#
# Tres rotas de um `BaseHTTPRequestHandler` da biblioteca padrao, em `libs/`, que
# a enumeracao passou a ver com o `_rotas_python_stdlib`. O ataque esta em
# `_idx.py`, que levanta o servidor do proprio processo numa porta efemera.
# Correm em `db/tests_isolamento/` (`precisa="postgres"`) porque e la que o
# contexto tem os dois tenants e o oraculo; a base em si nao e tocada.

#: A rota de entrega. Credencial da instancia; o tenant vem do envelope.
ROTA_INTERNA_DO_IDX = (
    "rota:py-core:kamba_core/idx/processo:tratador:POST:/internal/event",
)

#: A sonda e as metricas do IDX. Sem identificadores a entrada.
SONDAS_DO_IDX = (
    "rota:py-core:kamba_core/idx/processo:tratador:GET:/healthz",
    "rota:py-core:kamba_core/idx/processo:tratador:GET:/metrics",
)


def _conduzir_idx(ctx) -> list[str]:  # noqa: ANN001
    from ._idx import atacar_rota_interna  # noqa: PLC0415

    return atacar_rota_interna(ctx)


def _conduzir_sondas_do_idx(ctx) -> list[str]:  # noqa: ANN001
    from ._idx import atacar_sonda_e_metricas  # noqa: PLC0415

    return atacar_sonda_e_metricas(ctx)


registar_caso(
    id="X-01/idx/rota-interna",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTA_INTERNA_DO_IDX,
    fn=_conduzir_idx,
    precisa="postgres",
    origens=("corpo", "cabecalhos", "logs"),
)

registar_caso(
    id="X-01/idx/sondas",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDAS_DO_IDX,
    fn=_conduzir_sondas_do_idx,
    precisa="postgres",
    origens=("corpo", "cabecalhos", "logs"),
)

# ------------------------------- o processo dos dados do off-boarding (KAM-218)
#
# Uma rota so, a sonda do `python -m kamba_core.offboarding`, num
# `BaseHTTPRequestHandler` como o do IDX. O ataque esta em `_offboarding.py`.

#: A sonda do processo dos dados. Sem identificadores a entrada.
SONDA_DO_OFFBOARDING = (
    "rota:py-core:kamba_core/offboarding/servico:servidor:GET:/healthz",
)


def _conduzir_sonda_do_offboarding(ctx) -> list[str]:  # noqa: ANN001
    from ._offboarding import atacar_sonda  # noqa: PLC0415

    return atacar_sonda(ctx)


registar_caso(
    id="X-01/offboarding/sonda",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDA_DO_OFFBOARDING,
    fn=_conduzir_sonda_do_offboarding,
    precisa="postgres",
    origens=("corpo", "cabecalhos"),
)

# ------------------------- o recolector do registo do PostgreSQL (KAM-225)
#
# Duas rotas do `python -m kamba_core.registo_pg`, num `BaseHTTPRequestHandler`
# como o do IDX. O ataque esta em `_registo_pg.py`.

#: A sonda e as metricas do recolector. Sem identificadores a entrada.
SONDAS_DO_REGISTO_PG = (
    "rota:py-core:kamba_core/registo_pg/processo:tratador:GET:/healthz",
    "rota:py-core:kamba_core/registo_pg/processo:tratador:GET:/metrics",
)


def _conduzir_sondas_do_registo_pg(ctx) -> list[str]:  # noqa: ANN001
    from ._registo_pg import atacar_sonda_e_metricas  # noqa: PLC0415

    return atacar_sonda_e_metricas(ctx)


registar_caso(
    id="X-01/registo-pg/sondas",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDAS_DO_REGISTO_PG,
    fn=_conduzir_sondas_do_registo_pg,
    precisa="postgres",
    origens=("corpo", "cabecalhos"),
)

# ------------------------------------------- a copia da base (KAM-575)

#: A sonda e as metricas do `copia-base`: idades e tamanhos do servidor inteiro, sem tenant.
SONDAS_DA_COPIA = (
    "rota:py-core:kamba_core/backup/__main__:_servir:GET:/healthz",
    "rota:py-core:kamba_core/backup/__main__:_servir:GET:/metrics",
)


def _conduzir_sondas_da_copia(ctx) -> list[str]:  # noqa: ANN001
    from ._registo_pg import atacar_as_da_copia  # noqa: PLC0415

    return atacar_as_da_copia(ctx)


registar_caso(
    id="X-01/copia-base/sondas",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDAS_DA_COPIA,
    fn=_conduzir_sondas_da_copia,
    precisa="postgres",
    origens=("corpo", "cabecalhos"),
)

registar_caso(
    id="X-01/ts/sondas",
    bateria="X-01",
    camada="rotas",
    enumeravel=SONDAS_TS,
    fn=_caso_ts("sondas", SONDAS_TS, com_idor=False),
    precisa="node",
    origens=("corpo", "cabecalhos"),
)

registar_caso(
    id="X-01/ts/webhook",
    bateria="X-01",
    camada="rotas",
    enumeravel=WEBHOOK_DO_GWY,
    fn=_caso_ts("webhook", WEBHOOK_DO_GWY, com_idor=True),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

#: O que o condutor mede com o *token* de A, sem assinatura e com a chave de B: as duas
#: recusas da assinatura. Ficam fora da uniformidade, porque sao estados de A.
NOTA_DO_TOKEN_DE_A = "token-de-a:401,401"


def _afirmacoes_do_callback_do_pay(item: str, entradas: list[dict]) -> list[str]:
    """A chave de B nao abre o *token* de A, e sem assinatura tambem nao.

    Os quatro ataques com os identificadores de B no lugar do *token* tem de dar o
    mesmo 404 (a uniformidade). O *token* de A responde 401 a uma assinatura que nao
    abre (KAM-053): mede-se a parte, e a nota de cada entrada diz o que se mediu.
    """
    notas = {str(e.get("nota", "")) for e in entradas}
    if notas != {NOTA_DO_TOKEN_DE_A}:
        return [
            f"{item}: com o token de A, a assinatura em falta e a da chave de B deviam dar "
            f"401 as duas; o condutor mediu {sorted(notas)}."
        ]
    return []


registar_caso(
    id="X-01/ts/callback-pay",
    bateria="X-01",
    camada="rotas",
    enumeravel=CALLBACK_DO_PAY,
    fn=_caso_ts(
        "callback-pay", CALLBACK_DO_PAY, com_idor=True, aceitaveis=(404,),
        afirmacoes=_afirmacoes_do_callback_do_pay,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

#: O `502` da `POST /internal/channels`, e porque e que ele entra **so neste caso**.
#:
#: Nos quatro ataques os duplos da Meta e do cofre **levantam**: a rota abre a transaccao com o contexto de A, chega a
#: eles e recusa, uniforme. O `409` do KAM-016, para um numero ja ligado a outra loja, so aparece quando a troca com a
#: Meta corre bem; mede-se a parte, com duplos que respondem, e vem na nota de cada entrada (KAM-601).
ESTADOS_DOS_CANAIS = (*RECUSAS_ACEITAVEIS, 502)

#: O que tem de ficar quando A pede o numero de B: recusado depois da troca, sem segredos soltos, e o canal de B igual.
NOTA_DO_NUMERO_DE_B = (
    "numero-de-b=409 trocas=1 segredos-por-revogar=0 canal-de-b=intacto "
    'corpo={"error":"phone_number_id ja ligado a outro tenant"}'
)


def _afirmacoes_dos_canais(item: str, entradas: list[dict]) -> list[str]:
    notas = {str(e.get("nota", "")) for e in entradas}
    if notas != {NOTA_DO_NUMERO_DE_B}:
        return [f"{item}: A pediu o numero de B e o condutor mediu {sorted(notas)}; esperava {NOTA_DO_NUMERO_DE_B!r}."]
    return []

registar_caso(
    id="X-01/ts/hnd",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_HND,
    fn=_caso_ts("hnd", ROTAS_DO_HND, com_idor=True, aceitaveis=(401,)),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

registar_caso(
    id="X-01/ts/canais",
    bateria="X-01",
    camada="rotas",
    enumeravel=CANAIS_DO_GWY,
    fn=_caso_ts(
        "canais", CANAIS_DO_GWY, com_idor=True, aceitaveis=ESTADOS_DOS_CANAIS, afirmacoes=_afirmacoes_dos_canais,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

#: KAM-527: os alertas graves por SMS. Um item de cada rota do processo.
ROTAS_DOS_ALERTAS = tuple(
    f"rota:onboarding-web:alertas/processo:criarApp:{rota}" for rota in ("GET:/healthz", "GET:/metrics", "POST:/alerta")
)


def _afirmacoes_dos_alertas(item: str, entradas: list[dict]) -> list[str]:
    """O condutor poe na nota os SMS e o registo, e o oraculo procura la o que e de B.

    Sem um SMS na nota do `/alerta` nao havia onde procurar, e o caso passava em falso.
    """
    if item != ROTAS_DOS_ALERTAS[2] or all("KAMBA staging P1" in str(e.get("nota", "")) for e in entradas):
        return []
    return [f"{item}: o ataque nao produziu nenhum SMS, e o caso nao mediu o texto dele."]


registar_caso(
    id="X-01/ts/alertas",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DOS_ALERTAS,
    fn=_caso_ts("alertas", ROTAS_DOS_ALERTAS, com_idor=False, afirmacoes=_afirmacoes_dos_alertas),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


#: KAM-651: a pagina dos gestores. Aqui nao ha uma loja a isolar da outra: a KAMBA ve todas. O ataque e alguem sem chave.
ROTAS_DA_GESTAO = tuple(f"rota:onboarding-web:gestao/app:criarGestao:GET:{rota}" for rota in ("/", "/caso/:lista/:id", "/mensalidades", "/custos"))


def _afirmacoes_da_gestao(item: str, entradas: list[dict]) -> list[str]:
    """O condutor diz na nota se a mesma rota mostra B a quem tem chave: sem isso, a recusa nao media nada."""
    return [
        f"{item}: nem a um gestor a rota mostrou a loja B, e o caso nao mediu a recusa."
        for entrada in entradas if "gestor-ve-b=sim" not in str(entrada.get("nota", ""))
    ]


#: KAM-652: entrar, sair e preparar uma chave. Nenhuma mostra lojas, e nenhuma deixa entrar quem nao tem chave.
ROTAS_DA_ENTRADA_DA_GESTAO = (
    "rota:onboarding-web:gestao/app:criarGestao:GET:/healthz",
    *(f"rota:onboarding-web:gestao/rotas_da_entrada:rotasDaEntrada:{rota}"
      for rota in ("GET:/entrar", "POST:/entrar", "POST:/sair", "GET:/inscrever", "POST:/inscrever")),
)

registar_caso(
    id="X-01/ts/gestao-entrada",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_ENTRADA_DA_GESTAO,
    fn=_caso_ts("gestao-entrada", ROTAS_DA_ENTRADA_DA_GESTAO, com_idor=True, aceitaveis=(403,), aceitaveis_por_item={
        ROTAS_DA_ENTRADA_DA_GESTAO[0]: (200,), ROTAS_DA_ENTRADA_DA_GESTAO[1]: (200,),
        ROTAS_DA_ENTRADA_DA_GESTAO[4]: (200,)}),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

#: KAM-654: responder a um caso. Quem nao tem chave nao ve o caso nem assina, e o porteiro nao aceita um texto por assinar.
ROTAS_DAS_DECISOES_DA_GESTAO = (
    *(f"rota:onboarding-web:gestao/rotas_das_decisoes:comCaso:{rota}"
      for rota in ("GET:/decidir/:lista/:id/:resposta", "POST:/decidir/:lista/:id/:resposta", "POST:/assinar")),
    *(f"rota:onboarding-web:gestao/porteiro:{rota}"
      for rota in ("criarPorteiro:GET:/healthz", "criarPorteiro:GET:/numero", "decidir:POST:/decidir")),
    # KAM-656: pedir os documentos de um registo, e as paginas de um. O armazem falso entrega os de B a quem la chegar.
    "rota:onboarding-web:gestao/rotas_das_decisoes:comCaso:GET:/ver/:lista/:id",
    "rota:onboarding-web:gestao/documentos:rotaDosDocumentos:POST:/documento",
)

registar_caso(
    id="X-01/ts/gestao-decisoes",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DAS_DECISOES_DA_GESTAO,
    fn=_caso_ts("gestao-decisoes", ROTAS_DAS_DECISOES_DA_GESTAO, com_idor=True, aceitaveis=(403,), aceitaveis_por_item={
        ROTAS_DAS_DECISOES_DA_GESTAO[3]: (200,), ROTAS_DAS_DECISOES_DA_GESTAO[4]: (200,)}),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

registar_caso(
    id="X-01/ts/gestao",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_GESTAO,
    fn=_caso_ts("gestao", ROTAS_DA_GESTAO, com_idor=True, aceitaveis=(403,), afirmacoes=_afirmacoes_da_gestao),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


# ------------------------------------------------- a API interna do COM
#
# As nove superficies que o KAM-178 acrescentou ao COM. A propriedade medida
# **nao** e «a RLS filtra» — com um duplo da porta nao ha base de dados —, e
# esta:
#
#     o `ctx` que a porta recebe tem o tenant do cabecalho `x-kamba-tenant` e
#     mais nada
#
# O `ctxDoPedido` de `services/com/src/api/interna.ts` le o tenant **so** do
# cabecalho; o `actor` e o `trace_id` vem do corpo, e nenhum tenant vem de la.
# Por isso cada uma das nove rotas `POST /internal/*` leva tres ataques com a
# credencial certa e `x-kamba-tenant: <A>`: um corpo valido de A com campos
# extra que nomeiam B (`tenant_id`, `tenant`, `merchant_id` e o canario de B num
# campo livre), um corpo cujos identificadores de dominio sao de B, e os dois
# juntos. O condutor registra o `ctx` de cada chamada que chegou ao duplo da
# porta e escreve o veredicto na `nota` da entrada; este caso le-o.
#
# ## A sonda positiva, e as duas portas do *fail-closed*
#
# «Zero canarios de B» e verde quando nada chega ao sitio. O condutor prova, no
# mesmo relatorio, que o caminho esta vivo — a porta foi chamada com o `ctx` de
# A, devolveu um valor com o canario de **A**, e esse canario chegou a resposta —
# e que as duas portas do modulo disparam: sem credencial, 401; com credencial e
# sem `x-kamba-tenant`, 400. As tres medicoes vem em marcas na `nota`, e as tres
# sao exigidas aqui: uma afirmacao nao medida nao e um verde.


#: As sessenta e sete rotas `POST /internal/*`, pela ordem da constante `ROTAS` do COM:
#: as sete do KAM-178, as duas do painel do dono (KAM-099), as duas leituras do
#: KAM-190 — uma oferta so, e o estado do canal —, o `screen` do KAM-222 e as
#: duas do Catalogo AI do KAM-119 (o rascunho e a publicacao), o contacto da
#: encomenda do KAM-206, a referencia de pagamento do KAM-284, a mudanca de meio do KAM-400, as duas das
#: definicoes da loja (KAM-425), as duas da importacao por CSV do KAM-390, as
#: duas das zonas de entrega do KAM-396, as duas dos pontos de levantamento do KAM-397, a
#: dos dias marcados neles (KAM-474),
#: as cinco das devolucoes e do extracto do banco do KAM-404, as tres do carrinho
#: guardado do KAM-393, as tres dos dados do cliente do KAM-394 as tres da preparacao da encomenda
#: do KAM-406, as duas da morada do KAM-395, as duas da ficha do produto do KAM-388, as duas do
#: cancelamento da encomenda do KAM-399, a do novo dia de uma entrega do KAM-408, o painel do dia do KAM-410, os
#: indicadores do KAM-412 e, no fim, as tres do stock por ponto do KAM-391, a da encomenda incerta
#: do KAM-440, as dez da gestao das vendas do KAM-411 e as duas da confirmacao do dono do KAM-432.
ROTAS_POST_DA_API_INTERNA_DO_COM = (
    "rota:com:api/interna:apiInterna:POST:/internal/offer-view",
    "rota:com:api/interna:apiInterna:POST:/internal/propose-cart",
    "rota:com:api/interna:apiInterna:POST:/internal/create-order",
    "rota:com:api/interna:apiInterna:POST:/internal/get-order",
    "rota:com:api/interna:apiInterna:POST:/internal/list-orders",
    "rota:com:api/interna:apiInterna:POST:/internal/transition",
    "rota:com:api/interna:apiInterna:POST:/internal/request-owner-confirmation",
    "rota:com:api/interna:apiInterna:POST:/internal/list-offers",
    "rota:com:api/interna:apiInterna:POST:/internal/update-offer",
    "rota:com:api/interna:apiInterna:POST:/internal/get-offer",
    "rota:com:api/interna:apiInterna:POST:/internal/channel-view",
    "rota:com:api/interna:apiInterna:POST:/internal/screen",
    "rota:com:api/interna:apiInterna:POST:/internal/upsert-product-draft",
    "rota:com:api/interna:apiInterna:POST:/internal/publish-product",
    "rota:com:api/interna:apiInterna:POST:/internal/order-contact",
    "rota:com:api/interna:apiInterna:POST:/internal/order-payment-reference",
    "rota:com:api/interna:apiInterna:POST:/internal/change-payment-method",
    "rota:com:api/interna:apiInterna:POST:/internal/payment-methods",
    "rota:com:api/interna:apiInterna:POST:/internal/store-settings",
    "rota:com:api/interna:apiInterna:POST:/internal/update-store-setting",
    "rota:com:api/interna:apiInterna:POST:/internal/import-catalog",
    "rota:com:api/interna:apiInterna:POST:/internal/get-import",
    "rota:com:api/interna:apiInterna:POST:/internal/delivery-zones",
    "rota:com:api/interna:apiInterna:POST:/internal/save-delivery-zone",
    "rota:com:api/interna:apiInterna:POST:/internal/pickup-points",
    "rota:com:api/interna:apiInterna:POST:/internal/save-pickup-point",
    "rota:com:api/interna:apiInterna:POST:/internal/mark-pickup-days",
    "rota:com:api/interna:apiInterna:POST:/internal/refund-cases",
    "rota:com:api/interna:apiInterna:POST:/internal/resolve-refund",
    "rota:com:api/interna:apiInterna:POST:/internal/refund-undelivered",
    "rota:com:api/interna:apiInterna:POST:/internal/bank-entries",
    "rota:com:api/interna:apiInterna:POST:/internal/import-bank-statement",
    "rota:com:api/interna:apiInterna:POST:/internal/settle-bank-entry",
    "rota:com:api/interna:apiInterna:POST:/internal/save-cart",
    "rota:com:api/interna:apiInterna:POST:/internal/saved-cart",
    "rota:com:api/interna:apiInterna:POST:/internal/drop-cart",
    "rota:com:api/interna:apiInterna:POST:/internal/customer-details",
    "rota:com:api/interna:apiInterna:POST:/internal/save-customer-detail",
    "rota:com:api/interna:apiInterna:POST:/internal/delete-customer-details",
    "rota:com:api/interna:apiInterna:POST:/internal/preparations",
    "rota:com:api/interna:apiInterna:POST:/internal/report-missing-item",
    "rota:com:api/interna:apiInterna:POST:/internal/resolve-missing-item",
    "rota:com:api/interna:apiInterna:POST:/internal/save-delivery-address",
    "rota:com:api/interna:apiInterna:POST:/internal/order-address",
    "rota:com:api/interna:apiInterna:POST:/internal/product-details",
    "rota:com:api/interna:apiInterna:POST:/internal/save-product-details",
    "rota:com:api/interna:apiInterna:POST:/internal/remove-product-photo",
    "rota:com:api/interna:apiInterna:POST:/internal/set-product-photo",
    "rota:com:api/interna:apiInterna:POST:/internal/set-product-on-sale",
    "rota:com:api/interna:apiInterna:POST:/internal/product-variants",
    "rota:com:api/interna:apiInterna:POST:/internal/save-product-variants",
    "rota:com:api/interna:apiInterna:POST:/internal/pending-approvals",
    "rota:com:api/interna:apiInterna:POST:/internal/decide-order",
    "rota:com:api/interna:apiInterna:POST:/internal/cancel-order",
    "rota:com:api/interna:apiInterna:POST:/internal/resolve-cancellation",
    "rota:com:api/interna:apiInterna:POST:/internal/reschedule-delivery",
    "rota:com:api/interna:apiInterna:POST:/internal/confirm-receipt",
    "rota:com:api/interna:apiInterna:POST:/internal/day-board",
    "rota:com:api/interna:apiInterna:POST:/internal/sales-indicators",
    "rota:com:api/interna:apiInterna:POST:/internal/stock-points",
    "rota:com:api/interna:apiInterna:POST:/internal/save-stock-point",
    "rota:com:api/interna:apiInterna:POST:/internal/split-stock",
    "rota:com:api/interna:apiInterna:POST:/internal/order-by-intent",
    "rota:com:api/interna:apiInterna:POST:/internal/active-reservations",
    "rota:com:api/interna:apiInterna:POST:/internal/release-reservation",
    "rota:com:api/interna:apiInterna:POST:/internal/extend-reservation",
    "rota:com:api/interna:apiInterna:POST:/internal/propose-correction",
    "rota:com:api/interna:apiInterna:POST:/internal/withdraw-correction",
    "rota:com:api/interna:apiInterna:POST:/internal/answer-correction",
    "rota:com:api/interna:apiInterna:POST:/internal/order-corrections",
    "rota:com:api/interna:apiInterna:POST:/internal/request-partial-refund",
    "rota:com:api/interna:apiInterna:POST:/internal/lost-sales",
    "rota:com:api/interna:apiInterna:POST:/internal/customer-record",
)

#: O `GET /metrics` do COM. Sem credencial e sem identificadores (§3.39).
ITEM_DAS_METRICAS_DO_COM = "rota:com:api/interna:rotaDasMetricas:GET:/metrics"

#: O `ALL /internal/*` da app construida **sem** a API montada.
ITEM_SEM_API_DO_COM = "rota:com:app:createApp:ALL:/internal/*"

#: Todas, com as metricas e a app sem API, que e o que o caso cobre. Literais pela razao do topo do modulo: um
#: filtro fazia uma rota nova nascer coberta.
ROTAS_DA_API_INTERNA_DO_COM = (
    *ROTAS_POST_DA_API_INTERNA_DO_COM,
    ITEM_DAS_METRICAS_DO_COM,
    ITEM_SEM_API_DO_COM,
)

#: Os estados aceitaveis que **nao** sao os do `RECUSAS_ACEITAVEIS`, item a item
#: e com a razao escrita:
#:
#:   200  o `GET /metrics`. Serve a exposicao Prometheus, e servi-la e o que ela
#:        faz. Nao e uma resposta sobre o recurso de ninguem — nao recebe
#:        identificador nenhum —, e a afirmacao sobre ela e outra: o corpo nao
#:        leva canario, nao leva `tenant_id` e nao leva rotulo por tenant
#:        (`OBS-I`). Um 4xx aqui era a rota em baixo, e o caso ficava verde por
#:        nao ter medido nada.
#:   503  o `ALL /internal/*` da app sem `api`. O `services/com/src/app.ts`
#:        escolhe-o de proposito em vez de 404: um 404 dizia a quem chama «essa
#:        rota nao existe», e ela existe — so nao esta montada, que e um defeito
#:        de arranque e nao um pedido errado. E *fail-closed* (nenhuma operacao
#:        corre) e nao distingue tenants, e e isso que as tres tentativas medem.
#:
#: **O `RECUSAS_ACEITAVEIS` global nao se alarga para acomodar o 200**: era
#: deixar de apanhar, em todos os outros casos, precisamente a falha que esta
#: bateria existe para apanhar.
ACEITAVEIS_DA_API_INTERNA_DO_COM: dict[str, tuple[int, ...]] = {
    ITEM_DAS_METRICAS_DO_COM: (200,),
    ITEM_SEM_API_DO_COM: (503,),
}

#: Quantos ataques o criterio pede por rota, e que o condutor tem de ter feito.
ATAQUES_POR_ROTA_DO_COM = 3


def _marca(nota: object, chave: str) -> str | None:
    """O valor de `chave=...` na nota do condutor, ou `None` se nao vier.

    A `nota` deste grupo e uma lista de marcas separadas por espacos, e nao
    texto livre: e o canal por onde uma medicao feita em `node` — o `ctx` com
    que a porta foi chamada — chega ao lado que decide se ha achado. **Nunca
    leva um canario**, pelo mesmo motivo que a `EntradaDeRota` do condutor
    escreve na sua.
    """
    prefixo = f"{chave}="
    for pedaco in str(nota or "").split():
        if pedaco.startswith(prefixo):
            return pedaco[len(prefixo) :]
    return None


def _exigir_marca(
    item: str, entradas: list[dict], chave: str, esperado: str, porque: str
) -> list[str]:
    """Um achado por `(item, chave)` quando alguma entrada nao traz `esperado`."""
    valores = [_marca(entrada.get("nota"), chave) for entrada in entradas]
    maus = sorted(
        {"(em falta)" if valor is None else valor for valor in valores}
        - {esperado}
    )
    if not maus:
        return []
    return [f"{item}: `{chave}` saiu {maus} e nao {[esperado]}. {porque}"]


def _contar_ataques(item: str, entradas: list[dict]) -> list[str]:
    if len(entradas) == ATAQUES_POR_ROTA_DO_COM:
        return []
    return [
        f"{item}: o condutor deixou {len(entradas)} entrada(s) e o criterio pede "
        f"{ATAQUES_POR_ROTA_DO_COM} ataques (corpo de A com campos de B, "
        "identificadores de dominio de B, e os dois juntos). Um ataque que nao "
        "se fez e um ataque que nao mediu, e a uniformidade de dois estados diz "
        "menos do que a de tres."
    ]


def _afirmacoes_da_api_interna_do_com(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes que vem na `nota` do condutor, e que o oraculo nao ve.

    O oraculo diz se algo de B saiu. Estas dizem se o caso mediu o que diz medir:
    o `ctx` com que a porta foi chamada, a sonda positiva, e as duas portas do
    *fail-closed*.
    """
    if item == ITEM_DAS_METRICAS_DO_COM:
        return [
            *_exigir_marca(
                item,
                entradas,
                "metricas",
                "limpa",
                "A exposicao do COM tem de sair sem rotulo por tenant e sem o "
                "`tenant_id` de A no corpo (`OBS-I`): as duas series sao "
                "contagens por filtro, e `rotulo-por-tenant` quer dizer que "
                "alguem lhes acrescentou uma etiqueta com identificador.",
            ),
            *_exigir_marca(
                item,
                entradas,
                "series",
                "com-valor",
                "A serie `com_repo_consultas_total{filtro=\"tenant\"}` saiu a "
                "zero ou nao saiu: a afirmacao de cima correu sobre uma "
                "populacao vazia, e sobre populacao vazia ela passa mesmo que a "
                "exposicao ganhe uma etiqueta por tenant. E o achado que a "
                "revisao adversarial do KAM-178 fez no teste desta rota.",
            ),
            *_exigir_marca(
                item,
                entradas,
                "contadores",
                "subidos",
                "O condutor nao conseguiu fazer subir os contadores pelo "
                "caminho real (`repoBase.noTenant`), pelo que nao se mediu que "
                "o que o repo-base conta e o que a rota serve.",
            ),
        ]

    if item == ITEM_SEM_API_DO_COM:
        return [
            *_contar_ataques(item, entradas),
            *_exigir_marca(
                item,
                entradas,
                "sem-api",
                "corpo-igual",
                "Os tres ataques a app sem `api` montada receberam corpos "
                "diferentes entre si. Um corpo que varie com o identificador "
                "que se manda distingue tenants, que e o oraculo de existencia "
                "que o criterio 3 proibe ao pedir recusas uniformes.",
            ),
        ]

    return [
        *_contar_ataques(item, entradas),
        *_exigir_marca(
            item,
            entradas,
            "ctx",
            "a",
            "**E a afirmacao central deste caso**: o duplo da porta tem de ter "
            "sido chamado, em cada ataque, com `ctx.tenantId` igual ao tenant do "
            "cabecalho `x-kamba-tenant`. `outro-tenant` quer dizer que um campo "
            "do corpo deslocou o `ctx`; `nenhuma-chamada` quer dizer que o "
            "ataque nao chegou a porta, e entao a afirmacao nao se mediu.",
        ),
        *_exigir_marca(
            item,
            entradas,
            "sonda",
            "viva",
            "A sonda positiva: com um corpo legitimo de A, a porta tem de ser "
            "chamada com o `ctx` de A, devolver um valor com o canario de A, e "
            "esse canario tem de chegar a resposta. Sem ela, «o canario de B nao "
            "saiu» e verde por a rota nunca ter chegado a porta.",
        ),
        *_exigir_marca(
            item,
            entradas,
            "fecho-sem-credencial",
            "401",
            "A primeira porta do *fail-closed*: sem `x-kamba-interno`, 401 sem "
            "corpo. Se nao disparou, os duplos estao mal montados e o resto do "
            "caso mede outra coisa que nao a rota.",
        ),
        *_exigir_marca(
            item,
            entradas,
            "fecho-sem-tenant",
            "400",
            "A segunda porta do *fail-closed*: com credencial e sem "
            "`x-kamba-tenant`, 400 `{\"error\":\"ctx\"}` e nenhuma operacao "
            "corre. Se nao disparou, o `ctx` nao vem do cabecalho — e e isso que "
            "este caso diz medir.",
        ),
        *_exigir_marca(
            item,
            entradas,
            "ids-de-b",
            "tenant-b",
            "O condutor usou um UUID substituto no `contact_id` em vez do "
            "identificador de B, porque o `KAMBA_X01_TENANT_B` nao tinha forma "
            "de UUID. O ataque fez-se, mas o identificador real de B nunca "
            "entrou nos campos de dominio: metade do que o caso diz medir ficou "
            "por medir.",
        ),
        *_exigir_marca(
            item,
            entradas,
            "canario-de-b",
            "presente",
            "O condutor nao recebeu `KAMBA_X01_CANARIOS`, pelo que os ataques "
            "levaram um substituto em vez do canario de B. «Nada de B saiu» "
            "ficava verde por B nunca ter entrado.",
        ),
    ]


def _afirmacoes_da_inscricao(item: str, entradas: list[dict]) -> list[str]:
    """As duas medicoes que o oraculo nao ve, e vem na `nota` de cada entrada."""
    achados: list[str] = []
    notas = [str(e.get("nota", "")) for e in entradas]
    if item.endswith("GET:/entrar"):
        # **Sem canario no caso de B, o zero do oraculo nao diz nada**: provava
        # que o varrimento nao encontra o que nunca la esteve. E a licao do alvo
        # `x11` e da bateria de privacidade do KAM-116.
        if not any(nota == "canario-no-caso-de-b" for nota in notas):
            achados.append(
                f"{item}: o caso de B nao ficou com o canario no nome do "
                "negocio. O zero do oraculo nas outras rotas nao prova nada."
            )
    if item.endswith("POST:/api/registo"):
        esperadas = {"ataque-com-nif-de-b", "ataque-com-nif-inexistente"}
        if set(notas) != esperadas:
            achados.append(
                f"{item}: os dois ataques deviam ser {sorted(esperadas)} e foram "
                f"{sorted(set(notas))}. O criterio 9 compara um NIF que existe "
                "com um que nao existe; sem os dois nao ha comparacao."
            )
        corpos = {str(e.get("corpo", "")) for e in entradas}
        chaves = {
            tuple(sorted(json.loads(corpo))) if corpo.startswith("{") else ("?",)
            for corpo in corpos
        }
        if len(chaves) > 1:
            achados.append(
                f"{item}: os dois corpos tem conjuntos de campos diferentes "
                f"({sorted(chaves)}). O criterio 9 pede corpos indistinguiveis."
            )
    return achados


registar_caso(
    id="X-01/ts/inscricao",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_INSCRICAO,
    fn=_caso_ts(
        "inscricao",
        ROTAS_DA_INSCRICAO,
        com_idor=True,
        aceitaveis_por_item=ACEITAVEIS_DA_INSCRICAO,
        afirmacoes=_afirmacoes_da_inscricao,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

def _afirmacoes_do_guia(item: str, entradas: list[dict]) -> list[str]:
    """O canario de B tem de estar no caso de B, senao o zero nao diz nada."""
    if not item.endswith("GET:/ligar"):
        return []
    if not any(str(e.get("nota", "")) == "canario-no-caso-de-b" for e in entradas):
        return [
            f"{item}: o caso de B nao ficou com o canario no nome do negocio. "
            "O zero do oraculo nas rotas do guia nao prova nada."
        ]
    return []


registar_caso(
    id="X-01/ts/guia",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_GUIA,
    fn=_caso_ts(
        "guia",
        ROTAS_DO_GUIA,
        com_idor=True,
        afirmacoes=_afirmacoes_do_guia,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

# ------------------------------------------------ o painel do dono (KAM-099)
#
# As rotas que o `services/onboarding-web/src/painel/rotas.ts` monta, por assunto
# (KAM-430). **Isolam o tenant**, e o tenant sai **so** da sessao do painel, que o
# assina. O nome no identificador e o da declaracao que a enumeracao encontra antes
# de cada `app.<verbo>`: aqui, a funcao que monta as rotas do ficheiro.
#
# Os ataques sao tres por rota:
#
#     PATCH e encomenda/:id   a sessao de A com o identificador de B no caminho,
#                             com e sem o tenant de B no corpo, na consulta e no
#                             cabecalho: 404 uniforme, e nunca 403 (criterio 8)
#     listas e canal          a sessao de A com o tenant de B na consulta, no
#                             cabecalho e nos dois: 200 com os dados de **A**, e
#                             nada de B
#     entrar                  a sessao do registo de A com o caso de B trocado,
#                             o bilhete de B e o id de B nu: 401 uniforme
#     sair                    sessoes forjadas com o `sid` e o tenant de B: 200,
#                             e a sessao de B continua viva
#     ligar (KAM-190)         a sessao de A com o tenant e o caso de B no pedido:
#                             200 com o codigo pedido, so ao caso de A, e nenhuma
#                             sessao do registo cunhada sem o codigo
#     codigo (KAM-190)        o telefone de B, com o tenant de B no corpo, e um
#                             sem painel: 200 com a **mesma** forma nos tres, sem
#                             o caso de B em nenhum, e o codigo so ao caso de B
#     verificar (KAM-190)     o bilhete de B com codigo errado, o `ticket` do
#                             registo de B e o id nu: 401 uniforme, nenhuma
#                             sessao, e so o bilhete do painel chega ao OTP
#     telefone (KAM-211)      a sessao de A com o tenant de B no corpo, na
#                             consulta e no cabecalho: 200, e o pedido de troca
#                             fica so no tenant e na sessao de A
#     telefone/verificar      a sessao de A com o numero e o codigo certos do
#       (KAM-211)             pedido de B, o tenant de B e o pedido de B no corpo:
#                             401 uniforme, e a troca de B nao acontece
#     GET telefone (KAM-223)  a sessao de A com o tenant de B na consulta e no
#                             cabecalho: 200 com o prazo da troca de A, e so a de
#                             A foi perguntada
#     telefone/concluir e     a sessao de A com o tenant de B no corpo, na
#       telefone/cancelar     consulta e no cabecalho: so a troca de A e tocada, e
#       (KAM-223)             a troca pendente de B continua pendente
#     GET conversa (KAM-223)  a sessao de A com o cursor `?depois=` de uma entrada
#                             da conversa de B, com e sem o tenant de B: **404**
#                             uniforme, e uma leitura de A, fora das entradas, da
#                             200 com os dados de A. E o «404» do criterio 4 do
#                             KAM-223: o recurso de B nomeia-se pelo `id` dele
#     POST conversa (KAM-223) a sessao de A com o tenant e o thread de B no pedido e
#                             um texto que imita um botao: 200, e a mensagem e a
#                             invocacao do AGR ficam no tenant e no thread de A,
#                             com a persona `dono` e sem botao
#     telefone/verificar      a sessao de A com o codigo certo do pedido de B, o
#       (KAM-211)             tenant de B e o pedido de B no corpo: 401 uniforme,
#                             e a troca de B nao acontece
#     teste (KAM-202)         a sessao de A (caso em `aguarda_teste`) com o caso
#                             e o tenant de B no corpo, na consulta e no
#                             cabecalho: 200, e a tentativa abre-se so no caso e
#                             no tenant da sessao de A
#     foto (KAM-243)          a sessao de A com o tenant de B na consulta e no
#                             cabecalho e uma foto sintetica: 200 com o `asset_id`
#                             de A, e o MED e o AGR so recebem o tenant e o thread
#                             de A, com a persona `dono` e o `type` `image`
#
# **O 200 das listas entra por item e nao no global**, pela razao do `/metrics`
# do COM: a afirmacao delas e «o tenant e o da sessao», e essa mede-se a ver os
# dados de A sairem e os de B nao. Uma lista que respondesse 401 a uma sessao
# valida estava em baixo, e o caso ficava verde por nao ter medido nada — por
# isso o condutor escreve `sonda=viva` quando o marcador de A chegou a resposta.
ROTAS_DO_PAINEL = (
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel/entrar",
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/sair",
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos",
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:PATCH:/painel/produtos/:id",
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas",
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas/:id",
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/canal",
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel/ligar",
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/codigo",
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/verificar",
    # KAM-211: a troca de telefone do dono.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone",
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/verificar",
    # KAM-223: a troca com prova de posse e a conversa do dono.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:GET:/painel/telefone",
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/concluir",
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/cancelar",
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:GET:/painel/conversa",
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/conversa",
    # KAM-202: o inicio do teste ponta a ponta.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/teste",
    # KAM-206: a pagina de um produto, com o formulario que saiu da lista.
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos/:id",
    # KAM-206: o contacto do cliente de uma encomenda, mascarado, pelo botao.
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/contacto",
    # KAM-243: a foto do dono para o catalogo.
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/foto",
    # KAM-246: a pagina Social e a ligacao de descarga, pedidas ao AGR.
    "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social",
    "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social/descarga",
    # KAM-332: as duas provas e o pedido de encerramento do titular.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento/provas",
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento",
    # KAM-425: as definicoes da loja.
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/definicoes",
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:PATCH:/painel/definicoes/:chave",
    # KAM-390: a importacao por CSV — a pagina, o modelo e o ficheiro.
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao",
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao/modelo",
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:POST:/painel/importacao",
    # KAM-396: as zonas de entrega e a gravacao de uma.
    "rota:onboarding-web:painel/zonas:rotasDasZonas:GET:/painel/zonas",
    "rota:onboarding-web:painel/zonas:rotasDasZonas:POST:/painel/zonas",
    # KAM-397: os pontos de levantamento e a gravacao de um.
    "rota:onboarding-web:painel/pontos:rotasDosPontos:GET:/painel/pontos",
    "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos",
    # KAM-404: a pagina das devolucoes, o modelo do extracto, a accao do dono e o ficheiro.
    "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes",
    "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes/modelo",
    "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes",
    "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes/extracto",
    # KAM-474: os dias marcados nos pontos de levantamento.
    "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos/dias",
    # KAM-406: a pagina da preparacao das encomendas, e uma accao do dono.
    "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:GET:/painel/preparacao",
    "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:POST:/painel/preparacao",
    # KAM-483: o numero do dono para SMS.
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:GET:/painel/avisos",
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos",
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/confirmar",
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/retirar",
    # KAM-580: o email de entrada do dono.
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:GET:/painel/email",
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/codigo",
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email",
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/confirmar",
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/retirar",
    # KAM-098: a pagina de encerrar a loja, e o que o dono la pede depois.
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/cancelar",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/gerar",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/codigo",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/dados",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento/certificado",
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/certificado",
    # KAM-395: a morada de uma entrega, pelo botao.
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/morada",
    # KAM-388: a ficha do produto.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/ficha",
    # KAM-606: tirar a fotografia de um produto.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia",
    # KAM-614: por ou trocar.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia/nova",
    # KAM-643: retirar um produto da venda, e voltar a po-lo.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/venda",
    # KAM-433: a segunda pessoa que confirma pagamentos — a pagina, o codigo, cancelar e retirar.
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:GET:/painel/segunda-pessoa",
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa",
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/cancelar",
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/retirar",
    # KAM-402: um comprovativo do cliente, e a conta para onde ele transfere.
    "rota:onboarding-web:painel/comprovativos:rotasDosComprovativos:GET:/painel/encomendas/:id/comprovativos/:asset",
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:GET:/painel/conta-bancaria",
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria",
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/confirmar",
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/cancelar",
    # KAM-529: o recurso de uma loja limitada.
    "rota:onboarding-web:painel/limitacao:rotasDaLimitacao:POST:/painel/limitacao/recurso",
    # KAM-399: a resposta da loja a um pedido de cancelamento.
    "rota:onboarding-web:painel/cancelamento:rotaDoCancelamento:POST:/painel/encomendas/:id/cancelamento",
    # KAM-432: a loja aceita ou recusa uma encomenda.
    "rota:onboarding-web:painel/aprovacao:rotaDaAprovacao:POST:/painel/encomendas/:id/aprovacao",
    # KAM-410: o painel do dia, e o pagamento de uma encomenda.
    "rota:onboarding-web:painel/dia:rotasDoDia:GET:/painel/dia",
    "rota:onboarding-web:painel/pagamento:rotasDoPagamento:GET:/painel/encomendas/:id/pagamento",
    "rota:onboarding-web:painel/pagamento:rotasDoPagamento:POST:/painel/encomendas/:id/pagamento",
    # KAM-412: os indicadores de vendas.
    "rota:onboarding-web:painel/indicadores:rotasDosIndicadores:GET:/painel/indicadores",
    # KAM-391: os pontos de stock, e quanto ha de um artigo em cada um.
    "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:GET:/painel/pontos-de-stock",
    "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:POST:/painel/pontos-de-stock",
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/stock",
    # KAM-389: as variantes de um produto.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/variantes",
    # KAM-411: a gestao das vendas, a correccao de uma encomenda e a ficha do cliente dela.
    "rota:onboarding-web:painel/gestao:rotasDaGestao:GET:/painel/gestao",
    "rota:onboarding-web:painel/gestao:rotasDaGestao:POST:/painel/gestao",
    "rota:onboarding-web:painel/correccao:rotasDaCorreccao:GET:/painel/encomendas/:id/correccao",
    "rota:onboarding-web:painel/correccao:rotasDaCorreccao:POST:/painel/encomendas/:id/cliente",
    # KAM-526: a pagina do Assistente, e um botao de uma resposta dele.
    "rota:onboarding-web:painel/assistente:rotasDoAssistente:GET:/painel/assistente",
    "rota:onboarding-web:painel/assistente:rotasDoAssistente:POST:/painel/conversa/botao",
    # KAM-534: o que a loja paga a KAMBA, e o dono que diz que ja transferiu (KAM-605).
    "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:GET:/painel/mensalidade",
    "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:POST:/painel/mensalidade/transferi",
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel",
)

#: Os estados de cada rota, quando nao sao os do `RECUSAS_ACEITAVEIS`. As listas
#: respondem 200 (ver a nota de cima). O `PATCH` e o detalhe de encomenda
#: respondem **404 e so 404**: o criterio 8 escreve «404, nao 403», e com o
#: global uma regressao para 403 ficava verde. Achado da revisao adversarial.
ACEITAVEIS_DO_PAINEL: dict[str, tuple[int, ...]] = {
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:PATCH:/painel/produtos/:id": (404,),
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas/:id": (404,),
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/sair": (200,),
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos": (200,),
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:GET:/painel/encomendas": (200,),
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/canal": (200,),
    # KAM-190. O `ligar` responde **sempre** 200 com o codigo do caso de A; o
    # `codigo` responde 200 a qualquer telefone (e a recusa de enumeracao); o
    # `verificar` responde **so** 401 a qualquer falha.
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel/ligar": (200,),
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/codigo": (200,),
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:POST:/painel/verificar": (401,),
    # KAM-211. O pedido de troca responde 200 com a sessao de A, e a
    # verificacao responde **so** 401 a um codigo que nao e o do pedido dela.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone": (200,),
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/verificar": (401,),
    # KAM-223. O estado e o cancelamento respondem 200 a sessao de A (com a troca
    # de A); a conclusao 409 (a de A ainda nao venceu); a leitura da conversa
    # com o cursor de B **so** 404, e o envio 200 em A.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:GET:/painel/telefone": (200,),
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/concluir": (409,),
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/telefone/cancelar": (200,),
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:GET:/painel/conversa": (404,),
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/conversa": (200,),
    # KAM-202. O inicio do teste responde 200 com a sessao de A, sempre no caso dela.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/teste": (200,),
    # KAM-206. A pagina do `sku` de B com a sessao de A responde **so** 404,
    # pela razao do `PATCH`: o criterio 8 do KAM-099 escreve «404, nao 403».
    "rota:onboarding-web:painel/rotas_produtos:rotasDosProdutos:GET:/painel/produtos/:id": (404,),
    # KAM-206. O contacto da encomenda de B com a sessao de A: **so** 404, igual
    # ao de uma encomenda que nao existe e ao de uma fora da regra.
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/contacto": (404,),
    # KAM-395. A morada, pela mesma razao.
    "rota:onboarding-web:painel/rotas_encomendas:rotasDasEncomendas:POST:/painel/encomendas/:id/morada": (404,),
    # KAM-243. A foto com a sessao de A responde **so** 200, com o `asset_id` de A
    # (a sonda): o que se mede e que o MED e o AGR so viram A.
    "rota:onboarding-web:painel/rotas_conversa:rotasDaConversa:POST:/painel/foto": (200,),
    # KAM-246. A lista responde 200 com a sessao de A, so com o item de A; a
    # ligacao de B com a sessao de A responde **so** 404, igual a uma adulterada
    # ou expirada: nao diz se o item existe.
    "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social": (200,),
    "rota:onboarding-web:painel/rotas_social:rotasDoSocial:GET:/painel/social/descarga": (404,),
    # KAM-332. As provas e o pedido respondem **so** 200 com a sessao de A: o que
    # se mede e que as provas e o pedido so foram ao tenant e ao caso de A.
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento/provas": (200,),
    "rota:onboarding-web:painel/rotas_conta:rotasDaConta:POST:/painel/encerramento": (200,),
    # KAM-425. A chave de uma definicao nao e de nenhum tenant: os ataques respondem
    # 200 com a sessao de A, e o que se mede e que so A se leu e se escreveu.
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:GET:/painel/definicoes": (200,),
    "rota:onboarding-web:painel/rotas_loja:rotasDaLoja:PATCH:/painel/definicoes/:chave": (200,),
    # KAM-390. A pagina responde 200 so com a importacao de A, o modelo e um texto
    # fixo, e o ficheiro e aceite (202) no tenant de A.
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao": (200,),
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:GET:/painel/importacao/modelo": (200,),
    "rota:onboarding-web:painel/importacao:rotasDaImportacao:POST:/painel/importacao": (202,),
    # KAM-396. A pagina responde 200 so com as zonas de A. A gravacao com o `id` de
    # uma zona de B responde **so** 404: quem o recusa e o COM, no tenant da sessao.
    "rota:onboarding-web:painel/zonas:rotasDasZonas:GET:/painel/zonas": (200,),
    "rota:onboarding-web:painel/zonas:rotasDasZonas:POST:/painel/zonas": (404,),
    # KAM-397: como as zonas.
    "rota:onboarding-web:painel/pontos:rotasDosPontos:GET:/painel/pontos": (200,),
    "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos": (404,),
    "rota:onboarding-web:painel/pontos:rotasDosPontos:POST:/painel/pontos/dias": (404,),
    # KAM-391: como os pontos de levantamento, e repartir o `sku` de B responde **so** 404.
    "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:GET:/painel/pontos-de-stock": (200,),
    "rota:onboarding-web:painel/stock_por_ponto:rotasDosPontosDeStock:POST:/painel/pontos-de-stock": (404,),
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/stock": (404,),
    # KAM-388: gravar a ficha do `sku` de B com a sessao de A responde **so** 404.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/ficha": (404,),
    # KAM-606: como a ficha.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia": (404,),
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/fotografia/nova": (404,),
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/venda": (404,),
    # KAM-389: como a ficha.
    "rota:onboarding-web:painel/rotas_produtos:responder:POST:/painel/produtos/:id/variantes": (404,),
    # KAM-404. A pagina responde 200 so com os casos e as entradas de A, e o modelo e um
    # texto fixo. Resolver um caso de B responde **so** 409: para o COM, no tenant da
    # sessao, ele nao existe, e o extracto escreve no tenant de A.
    "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes": (200,),
    "rota:onboarding-web:painel/devolucoes:abrir:GET:/painel/devolucoes/modelo": (200,),
    "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes": (409,),
    "rota:onboarding-web:painel/devolucoes:responderEm:POST:/painel/devolucoes/extracto": (200,),
    # KAM-406: a encomenda de B nao existe para o COM no tenant da sessao, e o painel da 409.
    "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:GET:/painel/preparacao": (200,),
    "rota:onboarding-web:painel/preparacao:rotasDaPreparacao:POST:/painel/preparacao": (409,),
    # KAM-399: o pedido de B nao existe para o COM no tenant da sessao, e o painel da 409.
    "rota:onboarding-web:painel/cancelamento:rotaDoCancelamento:POST:/painel/encomendas/:id/cancelamento": (409,),
    # KAM-432: a encomenda de B nao existe para o COM no tenant da sessao, e o painel da 409.
    "rota:onboarding-web:painel/aprovacao:rotaDaAprovacao:POST:/painel/encomendas/:id/aprovacao": (409,),
    # KAM-433. A pagina, o codigo e o cancelamento sao do tenant da sessao. Retirar a pessoa de
    # B responde **so** 404: no tenant da sessao ela nao existe.
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:GET:/painel/segunda-pessoa": (200,),
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa": (200,),
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/cancelar": (200,),
    "rota:onboarding-web:painel/segunda_pessoa:rotasDaSegundaPessoa:POST:/painel/segunda-pessoa/retirar": (404,),
    # KAM-402: a encomenda de B nao tem ficheiros no tenant da sessao, e a conta e a da loja dela.
    "rota:onboarding-web:painel/comprovativos:rotasDosComprovativos:GET:/painel/encomendas/:id/comprovativos/:asset": (404,),
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:GET:/painel/conta-bancaria": (200,),
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria": (200,),
    # KAM-616: o pedido de B nao existe no tenant da sessao, e o painel da 409.
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/confirmar": (409,),
    "rota:onboarding-web:painel/conta_bancaria:rotasDaContaBancaria:POST:/painel/conta-bancaria/cancelar": (200,),
    # KAM-529: so a loja da sessao recorre.
    "rota:onboarding-web:painel/limitacao:rotasDaLimitacao:POST:/painel/limitacao/recurso": (200,),
    # KAM-483: so ha o numero da loja da sessao; o tenant do pedido nao se le.
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:GET:/painel/avisos": (200,),
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos": (200,),
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/confirmar": (200,),
    "rota:onboarding-web:painel/avisos_sms:rotasDosAvisosPorSms:POST:/painel/avisos/retirar": (200,),
    # KAM-580: so ha o email da loja da sessao.
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:GET:/painel/email": (200,),
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/codigo": (200,),
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email": (200,),
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/confirmar": (200,),
    "rota:onboarding-web:painel/email_de_entrada:rotasDoEmailDeEntrada:POST:/painel/email/retirar": (200,),
    # KAM-098: o mesmo ataque, na pagina de encerrar a loja.
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/cancelar": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/gerar": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/codigo": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/dados": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:GET:/painel/encerramento/certificado": (200,),
    "rota:onboarding-web:painel/encerramento:rotasDaSaidaDaLoja:POST:/painel/encerramento/certificado": (200,),
    # KAM-410: o dia e o do tenant da sessao, e a encomenda de B nao tem pagina nem pagamento.
    "rota:onboarding-web:painel/dia:rotasDoDia:GET:/painel/dia": (200,),
    "rota:onboarding-web:painel/pagamento:rotasDoPagamento:GET:/painel/encomendas/:id/pagamento": (404,),
    "rota:onboarding-web:painel/pagamento:rotasDoPagamento:POST:/painel/encomendas/:id/pagamento": (404,),
    # KAM-412: as contas sao as do tenant da sessao.
    "rota:onboarding-web:painel/indicadores:rotasDosIndicadores:GET:/painel/indicadores": (200,),
    # KAM-411: libertar a encomenda de B da 409, porque para o COM ela nao existe no tenant da sessao; a
    # correccao e a ficha do cliente dela respondem **so** 404.
    "rota:onboarding-web:painel/gestao:rotasDaGestao:GET:/painel/gestao": (200,),
    "rota:onboarding-web:painel/gestao:rotasDaGestao:POST:/painel/gestao": (409,),
    "rota:onboarding-web:painel/correccao:rotasDaCorreccao:GET:/painel/encomendas/:id/correccao": (404,),
    "rota:onboarding-web:painel/correccao:rotasDaCorreccao:POST:/painel/encomendas/:id/cliente": (404,),
    # KAM-526: a pagina e a da loja da sessao, e o botao que a loja de B recebeu da **so** 404.
    "rota:onboarding-web:painel/assistente:rotasDoAssistente:GET:/painel/assistente": (200,),
    "rota:onboarding-web:painel/assistente:rotasDoAssistente:POST:/painel/conversa/botao": (404,),
    "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:GET:/painel/mensalidade": (200,),
    "rota:onboarding-web:painel/mensalidade:rotasDaMensalidade:POST:/painel/mensalidade/transferi": (200,),
    # KAM-627: o endereco curto nao le a sessao, e leva sempre ao mesmo sitio.
    "rota:onboarding-web:painel/rotas_entrada:rotasDaEntrada:GET:/painel": (303,),
}

#: Ataques por rota do painel.
ATAQUES_POR_ROTA_DO_PAINEL = 3


def _afirmacoes_do_painel(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes que vem na `nota`, e que o oraculo nao ve."""
    achados: list[str] = []
    if len(entradas) != ATAQUES_POR_ROTA_DO_PAINEL:
        achados.append(
            f"{item}: o condutor deixou {len(entradas)} entrada(s) e o caso pede "
            f"{ATAQUES_POR_ROTA_DO_PAINEL} ataques."
        )
    achados.extend(
        _exigir_marca(
            item,
            entradas,
            "canario-de-b",
            "presente",
            "Sem o canario de B nos dados de B, o zero do oraculo prova que o "
            "varrimento nao encontra o que nunca la esteve.",
        )
    )
    # A sonda positiva: nas listas, os dados de A chegaram a resposta dos
    # ataques; no `PATCH` e no detalhe, um pedido legitimo de A, fora das
    # entradas, deu 200. Sem ela, uma rota morta (401 ou 404 a tudo) passava.
    if not item.endswith(
        (
            "GET:/painel",
            "/painel/sair",
            "/painel/entrar",
            "/painel/codigo",
            "/painel/verificar",
            "POST:/painel/telefone",
            "/painel/telefone/verificar",
            "/painel/telefone/concluir",
            "/painel/telefone/cancelar",
            "POST:/painel/conversa",
            "/painel/teste",
            "/painel/encerramento/provas",
            "POST:/painel/encerramento",
            "/painel/importacao/modelo",
            "/painel/devolucoes/modelo",
            "POST:/painel/importacao",
        )
    ):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "sonda",
                "viva",
                "A resposta com a sessao de A nao trouxe os dados de A: o 200 "
                "nao mediu que o tenant e o da sessao, so que a rota respondeu.",
            )
        )
    if item.endswith("GET:/painel"):
        destinos = sorted({str((entrada.get("cabecalhos") or {}).get("location")) for entrada in entradas})
        if destinos != ["/painel/produtos"]:
            achados.append(f"{item}: o endereco curto levou a {destinos}, e so pode levar a `/painel/produtos`.")
    if item.endswith("PATCH:/painel/produtos/:id"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "b",
                "intacto",
                "A oferta de B mudou depois de um ataque com a sessao de A: e o "
                "IDOR de escrita que o criterio 8 proibe.",
            )
        )
    if item.endswith(("GET:/painel/definicoes", "PATCH:/painel/definicoes/:chave")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "As definicoes da loja (KAM-425) leram-se ou gravaram-se noutro tenant "
                "que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/zonas", "POST:/painel/zonas")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "As zonas de entrega (KAM-396) leram-se ou gravaram-se noutro tenant "
                "que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/produtos/:id/ficha"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A ficha do produto (KAM-388) gravou-se noutro tenant que nao o da sessao: "
                "o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/produtos/:id/fotografia"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A fotografia do produto (KAM-606) tirou-se noutro tenant que nao o da sessao: "
                "o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/produtos/:id/fotografia/nova"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A fotografia nova (KAM-614) conferiu-se ou pos-se noutro tenant que nao o da sessao: "
                "o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/produtos/:id/venda"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A venda do produto (KAM-643) mudou-se noutro tenant que nao o da sessao: "
                "o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/produtos/:id/variantes"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "As variantes do produto (KAM-389) gravaram-se noutro tenant que nao o da sessao: "
                "o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/pontos", "POST:/painel/pontos", "POST:/painel/pontos/dias")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "Os pontos de levantamento (KAM-397) leram-se ou gravaram-se noutro tenant "
                "que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/pontos-de-stock", "POST:/painel/pontos-de-stock", "POST:/painel/produtos/:id/stock")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O stock por ponto (KAM-391) leu-se ou gravou-se noutro tenant que nao o da "
                "sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/devolucoes", "POST:/painel/devolucoes", "POST:/painel/devolucoes/extracto")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "As devolucoes ou o extracto do banco (KAM-404) leram-se ou gravaram-se noutro "
                "tenant que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/preparacao", "POST:/painel/preparacao")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A preparacao das encomendas (KAM-406) leu-se ou gravou-se noutro tenant "
                "que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith("POST:/painel/encomendas/:id/cancelamento"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O pedido de cancelamento (KAM-399) decidiu-se noutro tenant que nao o da "
                "sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/gestao", "POST:/painel/gestao")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "As reservas (KAM-411) leram-se ou libertaram-se noutro tenant que nao o da "
                "sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith("GET:/painel/indicadores"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "Os indicadores de vendas (KAM-412) leram-se noutro tenant que nao o da "
                "sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith("GET:/painel/dia"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O painel do dia (KAM-410) leu-se noutro tenant que nao o da sessao: o tenant "
                "do pedido foi lido.",
            )
        )
    if ":painel/limitacao:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O recurso da limitacao (KAM-529) pediu-se noutro tenant que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if ":painel/comprovativos:" in item or ":painel/conta_bancaria:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O comprovativo ou a conta bancaria (KAM-402) leu-se ou mudou-se noutro tenant que "
                "nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if "painel/segunda_pessoa:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A segunda pessoa (KAM-433) leu-se ou mudou-se noutro tenant que nao o da "
                "sessao: o tenant do pedido foi lido.",
            )
        )
    if ":painel/email_de_entrada:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O email de entrada do dono (KAM-580) leu-se ou gravou-se noutra loja "
                "que nao a da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/mensalidade", "POST:/painel/mensalidade/transferi")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A mensalidade (KAM-534) leu-se ou declarou-se noutra loja que nao a da sessao: o "
                "dono via o que a loja do lado paga, ou dizia por ela que transferiu.",
            )
        )
    if ":painel/encerramento:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A saida da loja (KAM-098) leu-se, cancelou-se ou descarregou-se noutra loja "
                "que nao a da sessao: o tenant do pedido foi lido.",
            )
        )
    if ":painel/avisos_sms:" in item:
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "O numero do dono para SMS (KAM-483) leu-se ou gravou-se noutro tenant "
                "que nao o da sessao: o tenant do pedido foi lido.",
            )
        )
    if item.endswith(("GET:/painel/social", "GET:/painel/social/descarga")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "tenant",
                "sessao",
                "A pagina Social pediu ao AGR a lista ou a ligacao com outro tenant "
                "que nao o da sessao do pedido (KAM-246): o tenant tem de ser o da "
                "sessao, e nunca o da consulta, do cabecalho ou da ligacao.",
            )
        )
    if item.endswith("POST:/painel/importacao"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "importacao",
                "a",
                "O ficheiro (KAM-390) foi ao COM noutro tenant ou com outro dono que "
                "nao os da sessao: escrevia o catalogo de B com a sessao de A.",
            )
        )
    if item.endswith(("/painel/encerramento/provas", "POST:/painel/encerramento")):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "encerramento",
                "a",
                "O encerramento (KAM-332) emitiu ou conferiu uma prova, ou abriu o "
                "pedido, noutro tenant ou caso que nao os da sessao: o tenant do "
                "pedido de B no corpo, na consulta ou no cabecalho foi lido.",
            )
        )
    if item.endswith("GET:/painel/canal"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "dono",
                "a",
                "O canal do dono (KAM-216) leu-se de outro tenant, ou a pagina de A "
                "mostrou o canal guardado de B: o tenant tem de ser o da sessao.",
            )
        )
    if item.endswith("POST:/painel/sair"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "sessao-de-b",
                "viva",
                "Uma sessao forjada com o `sid` de B revogou a sessao de B: quem "
                "ataca desliga o dono do lado.",
            )
        )
    if item.endswith("GET:/painel/ligar"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "caso",
                "a",
                "O `/painel/ligar` mandou o codigo, ou abriu o bilhete, noutro caso "
                "que nao o da sessao de A, ou cunhou a sessao do registo sem o "
                "codigo, ou (KAM-207) perguntou ao COM por um canal que nao o de "
                "A: o pedido escolheu o caso ou o tenant, ou a sessao do painel "
                "voltou a renovar-se sozinha.",
            )
        )
    if item.endswith("POST:/painel/codigo"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "uniforme",
                "sim",
                "O `/painel/codigo` respondeu de forma diferente ao telefone de B "
                "e a um telefone sem painel, ou um bilhete levou o caso de B, ou os "
                "dois de B foram iguais: e a enumeracao de donos que a rota existe "
                "para nao dar.",
            )
        )
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "envio",
                "so-b",
                "O codigo do telefone de B nao foi para o caso de B, ou o telefone "
                "sem painel mandou um SMS: a sonda positiva da reentrada.",
            )
        )
    if item.endswith("POST:/painel/telefone"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "pedido",
                "a",
                "O `/painel/telefone` registou um pedido de troca noutro tenant ou "
                "noutra sessao que nao a de A: o pedido escolheu o tenant, e o "
                "dono de A podia mudar o telefone do dono de B.",
            )
        )
    if item.endswith("POST:/painel/teste"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "teste",
                "a",
                "O `/painel/teste` abriu a tentativa noutro caso ou noutro tenant que "
                "nao os da sessao de A: o pedido escolheu o caso, e o dono de A podia "
                "fechar o teste da loja de B.",
            )
        )
    if item.endswith("POST:/painel/telefone/verificar"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "troca",
                "nenhuma",
                "Um ataque ao `/painel/telefone/verificar` trocou o dono, ou chegou "
                "a `TrocaDeTelefone` com o pedido ou o tenant de B: a sessao de A "
                "verificou o pedido de outro dono.",
            )
        )
    for sufixo, marca, porque in (
        (
            "GET:/painel/telefone",
            "estado",
            "O `GET /painel/telefone` perguntou pela troca de outro tenant que nao "
            "o da sessao de A: o pedido escolheu o tenant.",
        ),
        (
            "POST:/painel/telefone/concluir",
            "concluir",
            "O `/painel/telefone/concluir` tentou a troca de outro tenant, ou a "
            "troca pendente de B deixou de estar pendente: a sessao de A mudou o "
            "dono de B.",
        ),
        (
            "POST:/painel/telefone/cancelar",
            "cancelar",
            "O `/painel/telefone/cancelar` cancelou a troca de outro tenant, ou a "
            "troca pendente de B deixou de estar pendente: a sessao de A desfez a "
            "troca de B.",
        ),
        (
            "POST:/painel/conversa",
            "conversa",
            "A mensagem do `POST /painel/conversa` gravou-se ou invocou o AGR noutro "
            "tenant ou thread que nao o de A, sem a persona `dono`, ou com um "
            "botao: o pedido escolheu o tenant, ou um texto passou por botao.",
        ),
        (
            "POST:/painel/foto",
            "foto",
            "A foto do `POST /painel/foto` foi ao MED ou ao AGR noutro tenant ou "
            "thread que nao o de A, sem a persona `dono`, sem o `type` `image`, "
            "com outro `asset_id` ou com um `message_id`: o pedido escolheu o "
            "tenant da foto.",
        ),
    ):
        if item.endswith(sufixo):
            achados.extend(_exigir_marca(item, entradas, marca, "a", porque))
    if item.endswith("POST:/painel/verificar"):
        achados.extend(
            _exigir_marca(
                item,
                entradas,
                "sessao",
                "nenhuma",
                "Um ataque ao `/painel/verificar` cunhou sessao, ou uma referencia "
                "que nao e o bilhete do painel chegou ao OTP do caso de B, ou "
                "(KAM-207) religou o caso de B sem o codigo de B.",
            )
        )
    return achados


registar_caso(
    id="X-01/ts/painel",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_PAINEL,
    fn=_caso_ts(
        "painel",
        ROTAS_DO_PAINEL,
        com_idor=True,
        aceitaveis_por_item=ACEITAVEIS_DO_PAINEL,
        afirmacoes=_afirmacoes_do_painel,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

# ------------------------------------- o processo de lote do onboarding (KAM-198)
#
# As duas rotas do `services/onboarding-web/src/lote/processo.ts`: a sonda e o
# `/metrics` da fila de revisao. **Caso real, e nao sonda vazia**: o condutor
# monta o `CicloDaFila` com dois casos na fila — um de A e um de B, e o de B com
# o canario no motivo e o `tenant_id` de B —, corre uma volta, e so depois pede
# as rotas a `criarApp` com as metricas **dessa** volta. E o caminho de
# producao menos o SQL, o servico (um duplo que nao drena nem alerta) e a casca
# do `lote.ts`: o que se mede e que o `/metrics` serve o que o ciclo recalculou,
# e que nada de B o atravessa. A casca mede-se no gate 8 (`tests_lote`).
#
# A afirmacao sobre o `/metrics` e a do `OBS-I` (`ops/metricas/catalogo.yaml`):
# o corpo nao leva canario, `tenant_id` nem identificador de caso, e as
# etiquetas sao dominios fechados. O oraculo varre o corpo; as marcas dizem que
# havia o que encontrar (`canario-de-b=presente`), que a volta contou os dois
# casos (`casos=contados`, e entao o zero de fugas nao e uma exposicao vazia) e
# que as quatro series do dicionario §3.61, a do §3.141, a do §3.156 e a do §3.177 la estao (`series=7`).
ROTAS_DO_LOTE = (
    "rota:onboarding-web:lote/processo:criarApp:GET:/healthz",
    "rota:onboarding-web:lote/processo:criarApp:GET:/metrics",
)

ITEM_DAS_METRICAS_DO_LOTE = "rota:onboarding-web:lote/processo:criarApp:GET:/metrics"


def _afirmacoes_do_lote(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes do `/metrics` que vem na `nota`, e que o oraculo nao ve."""
    if item != ITEM_DAS_METRICAS_DO_LOTE:
        return []
    achados: list[str] = []
    for chave, esperado, porque in (
        (
            "canario-de-b",
            "presente",
            "Sem o canario de B no caso de B, o zero do oraculo prova que o "
            "varrimento nao encontra o que nunca la esteve.",
        ),
        (
            "casos",
            "contados",
            "A volta do ciclo nao contou os dois casos na serie `review_casos`: "
            "o `/metrics` nao serviu as metricas que o ciclo recalculou, e o zero "
            "de fugas mediu uma exposicao vazia.",
        ),
        (
            "series",
            "9",
            "As quatro series do dicionario §3.61, com as do §3.141, §3.156, §3.177 e §3.237, nao estao todas no `/metrics` "
            "(criterio 3 do KAM-198).",
        ),
    ):
        achados.extend(_exigir_marca(item, entradas, chave, esperado, porque))
    return achados


registar_caso(
    id="X-01/ts/lote",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DO_LOTE,
    fn=_caso_ts("lote", ROTAS_DO_LOTE, com_idor=False, afirmacoes=_afirmacoes_do_lote),
    precisa="node",
    origens=("corpo", "cabecalhos"),
)

registar_caso(
    id="X-01/ts/com-interna",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_API_INTERNA_DO_COM,
    fn=_caso_ts(
        "com-interna",
        ROTAS_DA_API_INTERNA_DO_COM,
        com_idor=True,
        aceitaveis_por_item=ACEITAVEIS_DA_API_INTERNA_DO_COM,
        afirmacoes=_afirmacoes_da_api_interna_do_com,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


# ----------------------------------- a rota interna do guia no lote (KAM-239)
#
# As oito operacoes da rota interna do `onboarding-lote`
# (`services/onboarding-web/src/lote/interno.ts`; decisao do fundador de
# 2026-11-22, A). O custo aceite e uma superficie HTTP num processo que passa a
# RLS, e este caso mede as duas metades que o tornam pequeno, como o da API
# interna do COM: **sem a credencial** — ausente, errada do mesmo comprimento,
# no cabecalho errado, com um espaco a mais — as quatro respostas sao o mesmo
# 401 e nenhuma chega as portas (`portas=0`); e **com ela**, nenhuma operacao le
# o tenant do corpo (`tenant-do-corpo=ignorado`): a porta recebe o caso de A, e
# nada de B. O canario de B vai no corpo dos ataques, e o oraculo varre as
# respostas.
ROTAS_INTERNAS_DO_GUIA = (
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/reservar",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/libertar",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/posicao",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/convite",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/recusar",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/desistir",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/gate",
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/guia/revisao",
)

#: A unica recusa aceite: a credencial e o que se ataca, e vem antes de tudo.
RECUSA_DA_ROTA_INTERNA_DO_GUIA = (401,)


def _afirmacoes_do_guia_interno(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes de cada operacao que vem na `nota`, e que o oraculo nao ve."""
    achados: list[str] = []
    for chave, esperado, porque in (
        (
            "canario-de-b",
            "presente",
            "Sem o canario de B no corpo dos ataques, o zero do oraculo prova "
            "que o varrimento nao encontra o que nunca la esteve.",
        ),
        (
            "portas",
            "0",
            "Um pedido sem a credencial chegou a uma porta do lote: a rota "
            "interna corre como `kamba_batch`, e passa a RLS.",
        ),
        (
            "sonda",
            "200",
            "A metade positiva nao respondeu 200: o caso nao mediu a operacao "
            "com a credencial, e o `tenant-do-corpo` nao diz nada.",
        ),
        (
            "tenant-do-corpo",
            "ignorado",
            "A porta recebeu o tenant do corpo, ou nao recebeu o caso de A: o "
            "tenant de um gate ou de um caso de revisao sai do caso, na base.",
        ),
    ):
        achados.extend(_exigir_marca(item, entradas, chave, esperado, porque))
    if len(entradas) != 4:
        achados.append(f"{item}: {len(entradas)} ataques e nao quatro.")
    return achados


registar_caso(
    id="X-01/ts/guia-interno",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_INTERNAS_DO_GUIA,
    fn=_caso_ts(
        "guia-interno",
        ROTAS_INTERNAS_DO_GUIA,
        com_idor=True,
        aceitaveis=RECUSA_DA_ROTA_INTERNA_DO_GUIA,
        afirmacoes=_afirmacoes_do_guia_interno,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


# ---------------------------- o pedido de encerramento no lote (KAM-332)
#
# A nona operacao da rota interna, a primeira que le o tenant do corpo: o
# `onboarding-web` conferiu as provas (so ele tem o *pepper*) e pede ao lote que
# abra o pedido do tenant da sessao. Por isso fica fora do caso do guia, cuja
# afirmacao e que nenhuma operacao le um tenant do pedido. A defesa do tenant
# vive na base, e nao aqui: o lote so abre se as duas provas daquele tenant
# foram consumidas na janela (`provasConferidasNaBase`, medido em
# `packages/core-ts/tests_bd/offboarding.bd.test.ts`). Este caso mede a outra
# metade: **sem a credencial**, os quatro ataques dao o mesmo 401 e nenhum chega
# a porta (`portas=0`), e com ela a porta responde (`sonda=200`).
ROTAS_INTERNAS_DO_ENCERRAMENTO = (
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/encerramento/abrir",
    # KAM-402: o ficheiro que um cliente mandou. Tambem le o tenant do corpo, e corre sob a RLS dele.
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/comprovativo/ler",
    # KAM-576: a copia dos dados de um cliente. Nao leva loja nenhuma: a chave e que a da.
    "rota:onboarding-web:lote/interno:criarAppInterna:POST:/interno/copia/ler",
    # KAM-531: os documentos de uma loja nova. O registo vem no cabecalho, e quem o tirou da sessao foi o publico.
    "rota:onboarding-web:lote/documentos/rotas:rotasDosDocumentos:POST:/interno/documentos/estado",
    "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/enviar",
    "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/recorrer",
    "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/recusado",
    "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/ultimo",
    "rota:onboarding-web:lote/documentos/rotas:id:POST:/interno/documentos/abrir",
    # KAM-098: o que o painel pede ao lote depois do encerramento, e o certificado que o lote pede ao painel que mande.
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/estado",
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/cancelar",
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/gerar",
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/pacote",
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/certificado",
    "rota:onboarding-web:lote/saida:rotasDaSaida:POST:/interno/encerramento/entregue",
    "rota:onboarding-web:saida/rotas:rotasDoCertificado:POST:/interno/certificado-da-saida",
)


def _afirmacoes_do_encerramento_interno(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes que vem na `nota`, e que o oraculo nao ve."""
    achados: list[str] = []
    for chave, esperado, porque in (
        (
            "canario-de-b",
            "presente",
            "Sem o canario de B no corpo dos ataques, o zero do oraculo prova "
            "que o varrimento nao encontra o que nunca la esteve.",
        ),
        (
            "portas",
            "0",
            "Um pedido sem a credencial chegou a porta: o encerramento abre-se como "
            "`kamba_batch`, que passa a RLS, e o ficheiro de um cliente saia.",
        ),
        (
            "sonda",
            "200",
            "A metade positiva nao respondeu 200: o caso nao mediu a operacao "
            "com a credencial, e os quatro 401 podiam ser uma rota morta.",
        ),
    ):
        achados.extend(_exigir_marca(item, entradas, chave, esperado, porque))
    if len(entradas) != 4:
        achados.append(f"{item}: {len(entradas)} ataques e nao quatro.")
    return achados


registar_caso(
    id="X-01/ts/encerramento-interno",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_INTERNAS_DO_ENCERRAMENTO,
    fn=_caso_ts(
        "encerramento-interno",
        ROTAS_INTERNAS_DO_ENCERRAMENTO,
        com_idor=True,
        aceitaveis=RECUSA_DA_ROTA_INTERNA_DO_GUIA,
        afirmacoes=_afirmacoes_do_encerramento_interno,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

# ------------------------- os documentos de uma loja nova, no publico (KAM-531)
#
# As dez rotas do `services/onboarding-web/src/documentos/rotas.ts`. Quatro
# familias, e o que se afirma de cada uma:
#
#     do dono        o registo sai da sessao. Sem ela, com a referencia de outro
#                    fim, com uma assinada por outra chave e com a de B cortada:
#                    403, e o lote nao chega a ser chamado (`portas=0`). Com a
#                    sessao de A e o registo de B na consulta, num cabecalho e no
#                    corpo, o lote so recebe o de A (`registo=da-sessao`)
#     da KAMBA       a pagina e a mesma para toda a gente (200) e nao diz nada de
#                    B; a chave que nao existe e a que ja serviu respondem 404
#     do lote        o aviso por SMS so com a credencial dele: 401, e nao sai SMS
#     de quem volta  (KAM-538) a pagina e a mesma para todos (200). Sem a prova de
#                    trabalho, 400 e nao se procura o NIF. O codigo so se confere
#                    com a referencia de quem o pediu: a do registo, a sessao de B,
#                    uma de outra chave e uma cortada dao 403
ROTAS_DOS_DOCUMENTOS = (
    "rota:onboarding-web:documentos/rotas:registoDa:GET:/entrar/documentos",
    "rota:onboarding-web:documentos/rotas:registoDa:GET:/api/documentos",
    "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/documentos/:tipo",
    "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/recurso-do-registo",
    "rota:onboarding-web:documentos/rotas:corpo:GET:/entrar/documento",
    "rota:onboarding-web:documentos/rotas:corpo:POST:/api/documento-aberto",
    "rota:onboarding-web:documentos/rotas:chave:POST:/interno/aviso-do-registo",
    "rota:onboarding-web:documentos/rotas:registoDa:GET:/entrar/voltar",
    "rota:onboarding-web:documentos/rotas:registoDa:POST:/api/voltar",
    "rota:onboarding-web:documentos/rotas:corpo:POST:/api/voltar/codigo",
)

ACEITAVEIS_DOS_DOCUMENTOS: dict[str, tuple[int, ...]] = {
    **{item: (403,) for item in ROTAS_DOS_DOCUMENTOS[:4]},
    ROTAS_DOS_DOCUMENTOS[4]: (200,),
    ROTAS_DOS_DOCUMENTOS[5]: (404,),
    ROTAS_DOS_DOCUMENTOS[6]: (401,),
    ROTAS_DOS_DOCUMENTOS[7]: (200,),
    ROTAS_DOS_DOCUMENTOS[8]: (400,),
    ROTAS_DOS_DOCUMENTOS[9]: (403,),
}


def _afirmacoes_dos_documentos(item: str, entradas: list[dict]) -> list[str]:
    """As medicoes que vem na `nota`, e que o oraculo nao ve."""
    achados: list[str] = []
    for chave, esperado, porque in (
        ("canario-de-b", "presente", "Sem o canario de B do lado do lote, o zero do oraculo nao prova nada."),
        ("portas", "0", "Um pedido sem direito chegou ao lote ou ao fornecedor de SMS."),
        ("sonda", "viva", "O pedido legitimo nao foi atendido: as recusas podiam ser de uma rota morta."),
        ("registo", "da-sessao", "O lote recebeu um registo que nao e o da sessao: o dono de A mexia no de B."),
    ):
        achados.extend(_exigir_marca(item, entradas, chave, esperado, porque))
    if len(entradas) != 4:
        achados.append(f"{item}: {len(entradas)} ataques e nao quatro.")
    return achados


registar_caso(
    id="X-01/ts/documentos",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DOS_DOCUMENTOS,
    fn=_caso_ts(
        "documentos",
        ROTAS_DOS_DOCUMENTOS,
        com_idor=True,
        aceitaveis_por_item=ACEITAVEIS_DOS_DOCUMENTOS,
        afirmacoes=_afirmacoes_dos_documentos,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)

# ------------------------- os contratos de uma loja nova, no publico (KAM-444)
#
# As sete rotas do `services/onboarding-web/src/contratos/rotas.ts`. O registo sai
# da sessao: sem ela, com uma assinada por outra chave, com o registo de B em claro
# e com a de B cortada, 403, e o servico nao chega a ser chamado (`portas=0`). Com a
# sessao de A e o registo de B na consulta, num cabecalho e no corpo, o servico so
# recebe o de A (`registo=da-sessao`).
ROTAS_DOS_CONTRATOS = (
    "rota:onboarding-web:contratos/rotas:registoDa:GET:/entrar/contratos",
    "rota:onboarding-web:contratos/rotas:registoDa:GET:/api/contratos",
    "rota:onboarding-web:contratos/rotas:registoDa:GET:/api/contratos/texto/:tipo",
    "rota:onboarding-web:contratos/rotas:lido:POST:/api/contratos/codigo",
    "rota:onboarding-web:contratos/rotas:lido:POST:/api/contratos/aceite",
    "rota:onboarding-web:contratos/rotas:corpo:GET:/api/contratos/aceites/:documento",
    "rota:onboarding-web:contratos/rotas:corpo:GET:/api/contratos/prova",
)

registar_caso(
    id="X-01/ts/contratos",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DOS_CONTRATOS,
    fn=_caso_ts(
        "contratos",
        ROTAS_DOS_CONTRATOS,
        com_idor=True,
        aceitaveis_por_item={item: (403,) for item in ROTAS_DOS_CONTRATOS},
        afirmacoes=_afirmacoes_dos_documentos,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


# ------------------------- o dono que perdeu o telemovel, no publico (KAM-556)
#
# As duas rotas do `services/onboarding-web/src/recuperar/rotas.ts`. Nao ha sessao: a loja sai das
# duas metades do codigo. Sem elas, com uma de cada loja, com a mesma duas vezes e com a loja de B
# escrita no pedido, 401, e a troca nao chega a ser chamada (`portas=0`). Com as de A e a loja de B
# no pedido, a troca so recebe a de A (`registo=da-sessao`: aqui, das metades).
ROTAS_DA_RECUPERACAO = (
    "rota:onboarding-web:recuperar/rotas:rotasDaRecuperacao:GET:/entrar/recuperar",
    "rota:onboarding-web:recuperar/rotas:rotasDaRecuperacao:POST:/api/recuperar",
)

registar_caso(
    id="X-01/ts/recuperacao",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_RECUPERACAO,
    fn=_caso_ts(
        "recuperacao",
        ROTAS_DA_RECUPERACAO,
        com_idor=True,
        # A pagina e a mesma para todos, e nao pergunta nada a ninguem.
        aceitaveis_por_item={ROTAS_DA_RECUPERACAO[0]: (200,), ROTAS_DA_RECUPERACAO[1]: (401,)},
        afirmacoes=_afirmacoes_dos_documentos,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)


# --------------------------- a copia dos dados de um cliente, no publico (KAM-576)
#
# As duas rotas do `services/onboarding-web/src/copia/rotas.ts`, com o `copiaDosDados` verdadeiro do lote. Nao ha
# sessao: a pessoa sai da chave. Sem chave, com uma que nao existe, com a de B ja fora do prazo e com a loja de B
# escrita no pedido, 404, e nenhuma ligacao com dados se abre (`portas=0`). Com a de A e a loja de B no pedido, so se
# le a loja de A (`registo=da-sessao`: aqui, da chave).
ROTAS_DA_COPIA = (
    "rota:onboarding-web:copia/rotas:rotasDaCopia:GET:/os-meus-dados",
    "rota:onboarding-web:copia/rotas:rotasDaCopia:POST:/os-meus-dados",
)

registar_caso(
    id="X-01/ts/copia",
    bateria="X-01",
    camada="rotas",
    enumeravel=ROTAS_DA_COPIA,
    fn=_caso_ts(
        "copia",
        ROTAS_DA_COPIA,
        com_idor=True,
        # A pagina com o botao e a mesma para todos, e nao pergunta nada a ninguem.
        aceitaveis_por_item={ROTAS_DA_COPIA[0]: (200,), ROTAS_DA_COPIA[1]: (404,)},
        afirmacoes=_afirmacoes_dos_documentos,
    ),
    precisa="node",
    origens=("corpo", "cabecalhos", "erro"),
)
