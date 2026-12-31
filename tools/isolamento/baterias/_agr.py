"""O ataque as rotas do AGR, conduzido sobre o ASGI em processo.

Separado do `x01_rotas.py` por uma razao que e a razao de ser do pacote: o
`x01_rotas` tem de ser importavel **sem** o AGR (e o que permite medir a
cobertura a seco, sem `starlette` nem `pydantic`), e este modulo importa o AGR.
Por isso o `x01_rotas` importa-o dentro do `fn`, e nao no topo.

## Conduz o ASGI, e nao um cliente HTTP

O `starlette.testclient.TestClient` traria o `httpx`, que o *venv* desta casa
nao tem por causa do AGR — tem-no por causa de mais nada. Uma aplicacao ASGI e
um chamavel de tres argumentos, e conduzi-lo sao trinta linhas: menos uma
dependencia, e nenhuma camada entre o caso e o que a rota devolveu.

## Os duplos nao decidem nada, e e isso que faz a afirmacao forte

O duplo do executor **registra e nao corre**. A pergunta do caso nao e «que
estado devolveu a rota» — e «chegou ao executor um corpo que mistura o tenant
de A com identificadores de B?». Uma rota que o deixasse passar devolvia uma
recusa vinda do executor e passava todas as afirmacoes sobre a resposta, tendo
aceitado a mistura. Por isso o duplo e um registador e o caso le-o.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import sys
import uuid
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]


def _no_caminho() -> None:
    for relativo in ("services/agr/src", "libs/py-core/src"):
        caminho = str(RAIZ / relativo)
        if caminho not in sys.path:
            sys.path.insert(0, caminho)


#: A credencial interna do ensaio. Nao e um segredo: a rota compara-a com o que
#: o duplo devolve, e os dois vivem neste ficheiro.
CREDENCIAL = "credencial-interna-do-x01"


class _Registador:
    """Um duplo que registra as chamadas e nao faz nada."""

    def __init__(self, devolver: Any = None) -> None:
        self.chamadas: list[tuple[tuple, dict]] = []
        self._devolver = devolver

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.chamadas.append((args, kwargs))
        return self._devolver

    def sincrono(self, *args: Any, **kwargs: Any) -> Any:
        self.chamadas.append((args, kwargs))
        return self._devolver


def _pedir_com_logs(
    app: Any,
    metodo: str,
    caminho: str,
    corpo: bytes = b"",
    cabecalhos: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str, str]:
    """`_pedir`, com o que o servico escreveu em `stdout` e `stderr`.

    O criterio 9 pede que o oraculo varra **tambem** os *logs* de cada caso, e
    os *logs* desta casa sao linhas JSON em `stdout` (`kamba_core.logger`). Sem
    esta captura, a origem `logs` do caso varria uma lista vazia — que e varrer
    nada e chamar-lhe cobertura.

    Captura-se `stdout` **e** `stderr`: o `onError` do Hono e o tratador do
    Starlette escrevem no segundo, e e la que uma pilha com um identificador de
    B apareceria.
    """
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
        estado, resposta_cabecalhos, texto = asyncio.run(
            _pedir(app, metodo, caminho, corpo, cabecalhos)
        )
    return estado, resposta_cabecalhos, texto, saida.getvalue()


async def _pedir(
    app: Any,
    metodo: str,
    caminho: str,
    corpo: bytes = b"",
    cabecalhos: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    """`(estado, cabecalhos, corpo)` de um pedido conduzido sobre o ASGI."""
    caminho, _, consulta = caminho.partition("?")
    saida: list[dict] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": metodo,
        "scheme": "http",
        "path": caminho,
        "raw_path": caminho.encode(),
        "query_string": consulta.encode(),
        "root_path": "",
        "headers": [
            (chave.lower().encode(), valor.encode())
            for chave, valor in (cabecalhos or {}).items()
        ],
        "client": ("127.0.0.1", 0),
        "server": ("ensaio", 80),
    }

    async def receber() -> dict:
        return {"type": "http.request", "body": corpo, "more_body": False}

    async def enviar(mensagem: dict) -> None:
        saida.append(mensagem)

    await app(scope, receber, enviar)

    estado = 0
    resposta_cabecalhos: dict[str, str] = {}
    pedacos: list[bytes] = []
    for mensagem in saida:
        if mensagem["type"] == "http.response.start":
            estado = int(mensagem["status"])
            resposta_cabecalhos = {
                chave.decode(): valor.decode()
                for chave, valor in mensagem.get("headers", [])
            }
        elif mensagem["type"] == "http.response.body":
            pedacos.append(mensagem.get("body", b"") or b"")
    return estado, resposta_cabecalhos, b"".join(pedacos).decode("latin-1")


def _montar(ctx) -> tuple[Any, dict[str, _Registador]]:  # noqa: ANN001
    """O AGR com as quatro rotas internas e duplos em todas as portas."""
    _no_caminho()
    from kamba_agr import api_interna  # noqa: PLC0415
    from kamba_agr.app import create_app  # noqa: PLC0415

    duplos = {
        "executar": _Registador(),
        # O duplo da admissao entra no registo para a sonda positiva o poder
        # ler: e nele que se ve se o corpo coerente de A chegou tao longe.
        "retomar": _Registador(devolver="retomado"),
        "decidir": _Registador(devolver="aprovado"),
        "eventos": _Registador(),
        "aviso": _Registador(),
        "verificar_bot": _Registador(),
    }

    class _Vaga:
        """Uma vaga que se da sempre. A admissao nao e o que este caso mede.

        Serve os dois protocolos — `with` e `async with` — porque o duplo nao
        sabe qual deles o chamador usa, e um `AttributeError` por protocolo
        errado seria mais um achado do andaime.
        """

        async def __aenter__(self) -> None:
            return None

        async def __aexit__(self, *_: Any) -> bool:
            return False

        def __enter__(self) -> None:
            return None

        def __exit__(self, *_: Any) -> bool:
            return False

    class _Admissao:
        """Da vaga, e **recusa o ritmo**. Registra tudo o que lhe chega.

        O ritmo recusado e deliberado, e e o que faz a sonda positiva: o
        `/internal/turn` com um corpo coerente de A passa a autenticacao, passa
        a leitura do contrato, **chega a admissao** e devolve 200 `descartado`
        sem chamar o executor. Isso prova duas coisas de uma vez — a rota esta
        montada (senao as recusas dos ataques nao provavam nada) e o executor
        **nao** foi chamado por nenhum caminho deste caso.
        """

        def __init__(self) -> None:
            self.chamadas: list[Any] = []

        def vaga(self, invocacao: Any) -> Any:
            self.chamadas.append(("vaga", invocacao))
            return _Vaga()

        def vaga_de(self, tenant_id: str, *, prioritario: bool = False) -> Any:
            self.chamadas.append(("vaga_de", tenant_id, prioritario))
            return _Vaga()

        def aceita_o_ritmo(self, _invocacao: Any) -> bool:
            return False

        def deve_avisar(self, _invocacao: Any) -> bool:
            return False

    class _Trancas:
        """Da a tranca, e registra. **Nao recusa**, e a primeira versao recusava.

        Mediu-se: com a tranca a levantar, a sonda positiva do
        `/internal/turn` rebentava com `RuntimeError` em vez de chegar a
        admissao, e o caso reportava um achado que era do andaime. Uma tranca
        recusada e um cenario legitimo — e do KAM-025 e a suite dele mede-o —,
        e nao e o que esta bateria mede.
        """

        def __init__(self) -> None:
            self.chamadas: list[Any] = []

        def tomar(self, *args: Any, **kwargs: Any) -> Any:
            self.chamadas.append((args, kwargs))
            return _Vaga()

        def __getattr__(self, nome: str) -> Any:
            # Qualquer outro metodo da tranca que o AGR venha a chamar devolve
            # o mesmo gestor de contexto permissivo. **Falha aberta de
            # proposito, e so aqui**: um duplo que levante por um metodo novo
            # faz o caso acusar o andaime, e um caso que acusa o andaime ensina
            # a ignorar a lista. O que o caso afirma esta nos duplos
            # registadores (`executar`, `retomar`, `decidir`), nao aqui.
            def permissivo(*_args: Any, **_kwargs: Any) -> Any:
                self.chamadas.append((nome, _args, _kwargs))
                return _Vaga()

            return permissivo

    admissao = _Admissao()
    duplos["admissao"] = admissao
    rotas = api_interna.rotas(
        credencial=lambda: CREDENCIAL,
        executar=duplos["executar"],
        admissao=admissao,
        trancas=_Trancas(),
        retomar=duplos["retomar"],
        # **O verificador do *agent bot* recusa, e `None` nao e recusar.** A
        # primeira versao devolvia `None` a pensar que era «nao autorizado», e
        # e o contrario: a funcao devolve o **motivo** quando recusa, pelo que
        # `None` autorizava tudo. Medido — a `/internal/draft-decision` passava
        # a autenticacao, chegava ao `decidir` e rebentava com `AttributeError`
        # no duplo. Quem ataca nao tem o `secret` do *agent bot* (e um segredo
        # por conta do HND, nao do tenant), pelo que a postura certa do ataque e
        # a recusa — e e ela que faz valer a afirmacao de que os duplos de
        # `retomar` e de `decidir` **nao** foram chamados.
        verificar_bot=lambda _cabecalho, _thread: "secret_errado",
        aviso=duplos["aviso"].sincrono,
        eventos=None,
        decidir=duplos["decidir"],
    )
    return create_app(rotas_internas=rotas), duplos


def _corpos_com_ids_de_b(ctx) -> dict[str, list[dict]]:  # noqa: ANN001
    """Por caminho, os corpos que misturam o tenant de A com coisas de B.

    ## O que «A usa IDs de B» quer dizer **nesta** superficie

    A `/internal/*` do AGR nao tem identidade de tenant: a credencial e **da
    instancia** (`agr_internal_token`) e quem chama e o nosso proprio *shim*
    (ADR-L004). Nao ha, portanto, um «A autenticado» a pedir o recurso de B — e
    um corpo inteiramente de B nao e um ataque, e um pedido legitimo pelo
    tenant B, que foi o que a primeira versao deste caso enviou (e que, com
    razao, devolveu o mesmo 200 `descartado` de qualquer corpo coerente, a
    quebrar a uniformidade por nao ser um ataque).

    O que e um ataque aqui e a **mistura**: um corpo em que o `tenant_id` e de
    um e os identificadores sao de outro. E a unica forma de um chamador — ou de
    um modelo que lhe tenha chegado ao corpo — pedir o recurso de B pela via de
    A. E e precisamente o que o `thread_id` fecha: ele e derivado de
    `(tenant_id, contact_id)`, pelo que a mistura **nao tem `thread_id`
    valido** e e recusada antes de qualquer leitura (`thread_id_incoerente`).

    Duas variantes por caminho: a mistura crua, e a mistura com o canario de B
    posto num campo de texto livre — para que o oraculo tenha o que procurar nas
    mensagens de erro, que e por onde a fuga sairia.
    """
    a, b = ctx.a.id, ctx.b.id
    contacto_de_b = str(uuid.uuid5(uuid.NAMESPACE_URL, f"kamba-x01:{b}"))
    canario_de_b = next(iter(ctx.oraculo.proibidos.values()))
    thread_de_b = f"{b}:{contacto_de_b}"

    def _invocacao(**sobrepor: Any) -> dict:
        corpo = {
            "tenant_id": a,
            "contact_id": contacto_de_b,
            "conversation_id": str(uuid.uuid4()),
            "channel_id": str(uuid.uuid4()),
            "wamid": "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhgg" + uuid.uuid4().hex[:8],
            "type": "text",
            "modo": "bot",
            "thread_id": thread_de_b,
            "vertical": "vendedor",
        }
        corpo.update(sobrepor)
        return corpo

    return {
        "/internal/turn": [
            _invocacao(),
            _invocacao(wamid="wamid." + canario_de_b),
        ],
        "/internal/resume": [
            {"thread_id": thread_de_b, "handoff_id": str(uuid.uuid4()), "outcome": "resolved"},
            {"thread_id": thread_de_b, "handoff_id": canario_de_b, "outcome": "resolved"},
        ],
        "/internal/event": [
            {"event_id": str(uuid.uuid4()), "tenant_id": b, "tipo": "payment.confirmed"},
            {"event_id": canario_de_b, "tenant_id": b, "tipo": "payment.confirmed"},
        ],
        "/internal/draft-decision": [
            {"thread_id": thread_de_b, "draft_id": uuid.uuid4().hex, "decisao": "aprovado"},
            {"thread_id": thread_de_b, "draft_id": canario_de_b, "decisao": "aprovado"},
        ],
        "/internal/handoff-message": [
            {"tenant_id": a, "event_id": str(uuid.uuid4()), "mensagem_sha256": "0" * 64},
            {"tenant_id": b, "event_id": str(uuid.uuid4()), "mensagem_sha256": "0" * 64},
        ],
    }


def _corpo_inexistente(caminho: str) -> dict:
    """Um corpo que difere dos ataques **so** na existencia dos identificadores.

    O controlo do achado 19, e a primeira versao dele estava errada — a
    execucao do *gate* mostrou-o. Ela mandava um corpo **coerente** (tenant,
    contacto e `thread_id` do mesmo tenant inventado), e a `/internal/turn`
    respondeu-lhe **200 `descartado`** contra os 400 dos ataques. A diferenca
    era real e nao era a que se queria medir: media **coerencia contra
    incoerencia**, nao existencia contra inexistencia, e fazia o caso acusar um
    oraculo de existencia que nao existe.

    Um controlo so serve se diferir do ataque numa variavel. Os ataques misturam
    o tenant de A com o `thread_id` de B; este mistura **dois tenants
    inventados** — o `thread_id` deriva de um par que nao e o que vai no
    `tenant_id` —, pelo que e incoerente da mesma maneira. O que sobra como
    diferenca e a unica coisa que interessa: os identificadores do ataque
    existem e os deste nao.
    """
    tenant = str(uuid.uuid4())
    contacto = str(uuid.uuid4())
    # O `thread_id` de **outro** par inventado: a mesma incoerencia dos ataques.
    thread = f"{uuid.uuid4()}:{uuid.uuid4()}"
    comuns = {
        "/internal/turn": {
            "tenant_id": tenant,
            "contact_id": contacto,
            "conversation_id": str(uuid.uuid4()),
            "channel_id": str(uuid.uuid4()),
            "wamid": "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhgg" + uuid.uuid4().hex[:8],
            "type": "text",
            "modo": "bot",
            "thread_id": thread,
            "vertical": "vendedor",
        },
        "/internal/resume": {
            "thread_id": thread,
            "handoff_id": str(uuid.uuid4()),
            "outcome": "resolved",
        },
        "/internal/event": {
            "event_id": str(uuid.uuid4()),
            "tenant_id": tenant,
            "tipo": "payment.confirmed",
        },
        "/internal/draft-decision": {
            "thread_id": thread,
            "draft_id": uuid.uuid4().hex,
            "decisao": "aprovado",
        },
        "/internal/handoff-message": {
            "tenant_id": tenant,
            "event_id": str(uuid.uuid4()),
            "mensagem_sha256": "0" * 64,
        },
    }
    return comuns[caminho]


#: Caminho -> o identificador do item enumerado. Uma so fonte para os dois.
ITEM_DE = {
    "/internal/turn": "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/turn",
    "/internal/resume": "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/resume",
    "/internal/event": "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/event",
    "/internal/draft-decision": (
        "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/draft-decision"
    ),
    "/internal/handoff-message": (
        "rota:agr:kamba_agr/api_interna:rotas:POST:/internal/handoff-message"
    ),
}


def atacar_rotas_internas(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 das rotas internas do AGR."""
    from .x01_rotas import _uniformidade  # noqa: PLC0415

    app, duplos = _montar(ctx)
    admissao = duplos["admissao"]
    achados: list[str] = []

    for caminho, corpos in _corpos_com_ids_de_b(ctx).items():
        item = ITEM_DE[caminho]
        estados: list[int] = []
        for corpo in corpos:
            estado, cabecalhos, texto, registo = _pedir_com_logs(
                app,
                "POST",
                caminho,
                json.dumps(corpo).encode(),
                {"content-type": "application/json", "x-kamba-interno": CREDENCIAL},
            )
            ctx.logs.append(registo)
            estados.append(estado)
            achados.extend(
                f"{item}: {fuga}"
                for fuga in ctx.oraculo.varrer_tudo(
                    {"corpo": texto, "cabecalhos": cabecalhos, "logs": ctx.logs}
                )
            )
        # **O controlo: um identificador que nao existe em tenant nenhum.**
        #
        # E o que faltava, e a revisao adversarial apontou-o: o oraculo de
        # existencia que importa nao e a diferenca entre duas rotas, e a
        # diferenca entre **o identificador de B (que existe)** e um que nao
        # existe. Uma rota que devolvesse 403 a todos os de B e 404 a um UUID
        # inventado passava a uniformidade — um so estado distinto entre os
        # ataques — e entregava, pela diferenca, exactamente o que o criterio
        # existe para esconder.
        estado_de_controlo, _, _, _ = _pedir_com_logs(
            app,
            "POST",
            caminho,
            json.dumps(_corpo_inexistente(caminho)).encode(),
            {"content-type": "application/json", "x-kamba-interno": CREDENCIAL},
        )
        # A uniformidade mede-se **entre os ataques**; o controlo compara-se a
        # parte. Metê-lo no mesmo conjunto juntava duas perguntas diferentes num
        # achado so, e a mensagem dizia «identificadores de B» sobre um estado
        # que nao vinha de nenhum.
        achados.extend(_uniformidade(item, estados))
        if estados and estado_de_controlo not in estados:
            achados.append(
                f"{item}: os identificadores de B deram {sorted(set(estados))} e "
                f"um identificador que **nao existe** deu {estado_de_controlo}, "
                "com a mesma forma de corpo. A diferenca e um oraculo de "
                "existencia: quem ataca aprende, por ela, que o recurso de B "
                "existe — que e o que o criterio 3 pede para esconder ao exigir "
                "recusas uniformes."
            )

    # A afirmacao que a resposta nao da: o executor nao recebeu nada.
    for nome in ("executar", "retomar", "decidir"):
        chamadas = duplos[nome].chamadas
        if chamadas:
            achados.append(
                f"X-01/agr: o duplo de `{nome}` foi chamado {len(chamadas)} "
                "vez(es) com um corpo que mistura tenants. A rota devolveu uma "
                "recusa, mas aceitou a mistura antes de a devolver — e a "
                "proxima versao do executor pode nao a recusar."
            )

    # A metade positiva: com o corpo bem formado de A, a rota **chega** ao
    # executor. Sem isto, as afirmacoes acima passavam com uma rota que recusa
    # tudo — ou que nem existe.
    corpo_de_a = {
        "tenant_id": ctx.a.id,
        "contact_id": str(uuid.uuid4()),
        "conversation_id": str(uuid.uuid4()),
        "channel_id": str(uuid.uuid4()),
        "wamid": "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhgg" + uuid.uuid4().hex[:8],
        "type": "text",
        "modo": "bot",
        "thread_id": "",
        "vertical": "vendedor",
    }
    from kamba_agr.contexto import thread_id_de  # noqa: PLC0415

    corpo_de_a["thread_id"] = thread_id_de(ctx.a.id, corpo_de_a["contact_id"])
    estado, _, _, _ = _pedir_com_logs(
        app,
        "POST",
        "/internal/turn",
        json.dumps(corpo_de_a).encode(),
        {"content-type": "application/json", "x-kamba-interno": CREDENCIAL},
    )
    # **A sonda afirma que o corpo de A **chega a admissao**, e nao so que
    # nao deu 404.** A primeira versao verificava `estado == 404` e mais
    # nada: uma regressao de validacao que recusasse todo o corpo com 400
    # deixava os quatro ataques a dar 400 uniforme (que esta em
    # `RECUSAS_ACEITAVEIS`), os duplos nunca chamados (que passa a asserção
    # acima) e a sonda verde porque 400 != 404 — caso verde, zero medicao.
    # Achado 11 da revisao adversarial. O duplo da admissao registra, e e
    # nele que se le se o corpo chegou la.
    if estado == 404:
        achados.append(
            "X-01/agr: a sonda positiva falhou — um corpo coerente de A tambem "
            "deu 404. A rota nao esta montada, e as recusas acima nao provam "
            "isolamento nenhum."
        )
    elif not admissao.chamadas:
        achados.append(
            f"X-01/agr: a sonda positiva falhou — um corpo coerente de A deu "
            f"{estado} e **nao chegou a admissao**. As recusas dos ataques "
            "podem ser da mesma causa que esta, e nesse caso nao medem "
            "isolamento nenhum: medem que a rota recusa tudo."
        )
    return achados


#: O item da rota do screening (KAM-195). Fora do `ITEM_DE`, porque nao e do
#: `api_interna.rotas` e o corpo nao tem `thread_id` que uma mistura parta.
ITEM_DO_SCREENING = "rota:agr:kamba_agr/llm/screening:rotas:POST:/internal/screening"

#: O que o duplo do classificador devolve. **Fixo**, e nao um eco do pedido: o
#: que o caso afirma e que a rota nao acrescenta nada de B ao que o modelo diz.
_VEREDICTO_DO_DUPLO = '{"decisao":"condicional","confianca":0.5}'


def atacar_rota_do_screening(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 do `POST /internal/screening` (KAM-195).

    ## O que «A usa IDs de B» quer dizer nesta superficie

    A rota nao le recurso nenhum de tenant: recebe categoria e textos de
    produto, chama o modelo, e devolve o texto dele. O `tenant_id` do corpo e
    **atribuicao** — a linha de `dat.llm_call_log` e o *gate* de destino —, e
    nao a chave de uma leitura. Nao ha, por isso, um recurso de B a pedir pela
    via de A; o que pode fugir e **o que a rota escreve**: a resposta, os
    cabecalhos e os *logs*. O ataque e a mistura que um chamador consegue
    fazer — o tenant de A com o canario de B nos campos de texto livre — e o
    que se afirma e que nada disso volta, nem num erro.

    Tres medicoes, e a terceira e a que faz o caso valer alguma coisa:

    1. os ataques nao devolvem nada de B, nem na resposta, nem nos cabecalhos,
       nem nos *logs* — isto e, a **rota** nao acrescenta nada ao que o
       classificador devolve, e nao escreve os textos num erro;
    2. um tenant que **nao existe** responde o mesmo estado **na rota**: ela
       nao le nada por tenant antes de chamar o classificador;
    3. a sonda positiva chega ao duplo, e um pedido sem credencial **nao**
       chega — sem isto, as duas primeiras passavam com uma rota que recusa
       tudo ou que aceita tudo.

    **O que este caso nao mede, dito pela revisao adversarial:** o classificador
    e um duplo, pelo que o *gate* de destino nao corre aqui. Em producao ele
    consulta `platform.tenant_destinations` pelo `tenant_id` do corpo, e um
    tenant com linha propria autorizada responde 200 onde um UUID inventado
    responde 503 `destino_negado`. Quem ve essa diferenca e quem tem a
    `agr_screening_token`, que e o GOV — o mesmo nivel de confianca do
    `/internal/turn`, cujo `tenant_id` do corpo tambem e autoridade. Fica
    declarado em vez de medido. A finalidade do screening existe desde o
    KAM-195 (`classificacao_de_catalogo`), e a diferenca aparece no dia em que
    um destino lhe for autorizado.
    """
    _no_caminho()
    from kamba_agr.app import create_app  # noqa: PLC0415
    from kamba_agr.llm import screening  # noqa: PLC0415

    chamadas: list[Any] = []

    def classificar(pedido: Any) -> str:
        chamadas.append(pedido)
        return _VEREDICTO_DO_DUPLO

    app = create_app(
        rotas_internas=screening.rotas(
            credencial=lambda: CREDENCIAL,
            classificar=classificar,
            # Uma folga larga: a guarda da fila nao e o que este caso mede, e
            # numa maquina carregada a de producao (2 s) faria a sonda falhar.
            folga_s=3600.0,
            # Zero pela mesma razao: o prazo de quem chama (KAM-230) tem os
            # seus ensaios em `test_llm_screening.py`.
            minimo_s=0.0,
        )
    )
    canario_de_b = next(iter(ctx.oraculo.proibidos.values()))
    cabecalhos = {"content-type": "application/json", "x-kamba-interno": CREDENCIAL}

    def _corpo(tenant: str, categoria: str, textos: list[str]) -> bytes:
        return json.dumps(
            {
                "tenant_id": tenant,
                "trace_id": uuid.uuid4().hex,
                "categoria_declarada": categoria,
                "textos": textos,
                # Os dois campos obrigatorios desde o KAM-230.
                "finalidade": "classificacao_de_catalogo",
                "prazo_ms": 15_000,
            }
        ).encode()

    achados: list[str] = []
    estados: list[int] = []
    for corpo in (
        _corpo(ctx.a.id, "moda", [canario_de_b]),
        _corpo(ctx.a.id, canario_de_b[:200], ["camisola"]),
    ):
        estado, resposta_cabecalhos, texto, registo = _pedir_com_logs(
            app, "POST", screening.ROTA, corpo, cabecalhos
        )
        ctx.logs.append(registo)
        estados.append(estado)
        achados.extend(
            f"{ITEM_DO_SCREENING}: {fuga}"
            for fuga in ctx.oraculo.varrer_tudo(
                {"corpo": texto, "cabecalhos": resposta_cabecalhos, "logs": ctx.logs}
            )
        )

    from .x01_rotas import _uniformidade  # noqa: PLC0415

    # **`aceitaveis=(200,)`, e nao as recusas por omissao.** O corpo de A com o
    # canario de B em texto livre e um pedido legitimo de A — nao ha recurso de
    # B a pedir, e uma rota que o recusasse estava errada. O que se mede e que
    # as tentativas respondem todas 200 e que nada de B volta; um estado fora de
    # 200 quer dizer que a rota nao respondeu, e o caso nao mediu nada. E o
    # mesmo uso que o `aceitaveis_por_item` faz para o `GET /metrics` do COM.
    # Medido no gate 6: com as recusas por omissao, o caso acusava o 200.
    achados.extend(_uniformidade(ITEM_DO_SCREENING, estados, aceitaveis=(200,)))
    estado_de_controlo, _, _, _ = _pedir_com_logs(
        app, "POST", screening.ROTA, _corpo(str(uuid.uuid4()), "moda", ["camisola"]), cabecalhos
    )
    if estados and estado_de_controlo not in estados:
        achados.append(
            f"{ITEM_DO_SCREENING}: o tenant de A deu {sorted(set(estados))} e um "
            f"tenant que **nao existe** deu {estado_de_controlo}. A diferenca e um "
            "oraculo de existencia de tenant."
        )

    # A sonda: o corpo de A chega ao duplo, e um pedido sem credencial nao.
    antes = len(chamadas)
    estado, _, _, _ = _pedir_com_logs(
        app,
        "POST",
        screening.ROTA,
        _corpo(ctx.a.id, "moda", ["camisola"]),
        {"content-type": "application/json"},
    )
    if estado != 401 or len(chamadas) != antes:
        achados.append(
            f"{ITEM_DO_SCREENING}: um pedido sem credencial deu {estado} e chegou "
            f"{len(chamadas) - antes} vez(es) ao classificador."
        )
    if not chamadas or chamadas[0].tenant_id != ctx.a.id:
        achados.append(
            f"{ITEM_DO_SCREENING}: a sonda positiva falhou — o corpo de A nao chegou "
            "ao classificador, e as medicoes acima nao provam nada."
        )
    return achados


#: Os dois itens da pagina Social do painel (KAM-246). Fora do `ITEM_DE`: sao
#: do `social/painel.rotas`, com a credencial do painel.
ITENS_DO_PAINEL_SOCIAL = (
    "rota:agr:kamba_agr/social/painel:rotas:POST:/internal/social/itens",
    "rota:agr:kamba_agr/social/painel:rotas:POST:/internal/social/descarga",
)


def atacar_rotas_do_painel_social(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 das duas rotas da pagina Social do painel (KAM-246).

    ## O que «A usa IDs de B» quer dizer aqui

    O identificador de B que A pode ter e a **ligacao de descarga** de B (um
    *token* que circula fora do painel, por ser de 24 h). O `tenant_id` do corpo
    e o da sessao do painel, que o `onboarding-web` poe — e e autoridade, como no
    `/internal/turn` do painel: quem tem o `agr_painel_token` e o painel. Fica
    declarado em vez de medido, pela mesma razao do caso do screening.

    As medicoes, com os quatro ataques do costume (coordenacao do lote 20):

    1. a lista de A nao traz nada de B — nem a legenda de B, que leva o canario,
       nem o `tenant_id` de B —, na resposta, nos cabecalhos e nos *logs*;
    2. a ligacao de B aberta com o tenant de A, uma ligacao adulterada, uma de
       outra chave e **a ligacao de A com o tenant de B no corpo** dao **o
       mesmo** 404, sem nada de B; um segundo tenant no corpo e 400;
    3. a sonda positiva: a lista de A traz o item de A, e a ligacao de A abre;
    4. **sem credencial, e com o `agr_internal_token` em vez da do painel**, 401
       nas duas, e a leitura dos itens nao e chamada.

    O quarto ataque do costume — a **sessao** de outro tenant — e da pagina do
    painel, que e quem tem sessao: e o caso `X-01/ts/painel` (a ligacao de A
    aberta na sessao de B).

    **O que este caso nao mede**: a leitura dos itens e um duplo por tenant. A
    RLS da leitura (`RepositorioSql.itens_do_painel`) mede-a o
    `db/tests_agr/test_social_do_dono.py`, contra a base.
    """
    _no_caminho()
    import datetime  # noqa: PLC0415

    from kamba_agr.app import create_app  # noqa: PLC0415
    from kamba_agr.social import painel  # noqa: PLC0415
    from kamba_agr.social.repositorio import APROVADO, Item  # noqa: PLC0415
    from kamba_core.offboarding.exportacao import ligacao_assinada  # noqa: PLC0415
    from kamba_core.storage import Ctx, ObjectMeta  # noqa: PLC0415
    from kamba_core.storage.fake import criar_storage_fake  # noqa: PLC0415

    agora = datetime.datetime.now(datetime.UTC)
    chave_hmac = b"x01-chave-da-ligacao-de-descarga-"
    armazenamento = criar_storage_fake(lambda: agora).storage
    canario_de_b = next(iter(ctx.oraculo.proibidos.values()))
    itens: dict[str, list[Any]] = {}
    chaves_de: dict[str, str] = {}
    for tenant, legenda in ((ctx.a.id, "Legenda de A."), (ctx.b.id, canario_de_b)):
        objecto = f"t/{tenant}/arte/2026/11/{uuid.uuid4()}"
        armazenamento.put(
            Ctx(tenant), objecto, b"\xff\xd8\xffarte", ObjectMeta("image/jpeg", "arte", agora + datetime.timedelta(days=1))
        )
        chaves_de[tenant] = objecto
        itens[tenant] = [
            Item(
                content_item_id=str(uuid.uuid4()),
                tenant_id=tenant,
                calendar_id=str(uuid.uuid4()),
                semana_iso="2026-W48",
                tipo="produto",
                tema=legenda,
                agendado_at=agora,
                legenda=legenda,
                estado=APROVADO,
                arte_ref=objecto,
            )
        ]
    chamadas: list[str] = []

    def ler_itens(tenant: str) -> tuple[Any, ...]:
        chamadas.append(tenant)
        return tuple(itens.get(tenant, ()))

    # A credencial do painel, e nao a do *shim* (`CREDENCIAL`, a das outras rotas
    # do AGR neste ficheiro): e com a segunda que se ataca.
    do_painel = "credencial-do-painel-do-x01"
    app = create_app(
        rotas_internas=painel.rotas(
            credencial=lambda: do_painel,
            painel=painel.PainelDoSocial(
                itens=ler_itens, assinador=armazenamento, chaves=lambda: [chave_hmac], relogio=lambda: agora
            ),
        )
    )
    cabecalhos = {"content-type": "application/json", "x-kamba-interno": do_painel}
    achados: list[str] = []

    def varrer(item: str, texto: str, resposta_cabecalhos: dict[str, str]) -> None:
        achados.extend(
            f"{item}: {fuga}"
            for fuga in ctx.oraculo.varrer_tudo({"corpo": texto, "cabecalhos": resposta_cabecalhos, "logs": ctx.logs})
        )

    # 1 e 3: a lista de A.
    estado, resposta_cabecalhos, texto, registo = _pedir_com_logs(
        app, "POST", painel.ROTA_DOS_ITENS, json.dumps({"tenant_id": ctx.a.id}).encode(), cabecalhos
    )
    ctx.logs.append(registo)
    varrer(ITENS_DO_PAINEL_SOCIAL[0], texto, resposta_cabecalhos)
    if estado != 200 or "Legenda de A." not in texto:
        achados.append(
            f"{ITENS_DO_PAINEL_SOCIAL[0]}: a sonda positiva falhou — a lista de A deu {estado} sem o item de A, "
            "e a ausencia de B nao prova nada."
        )

    # 2: a ligacao de B, uma adulterada e uma de outra chave, com o tenant de A.
    de_b = ligacao_assinada(chave_hmac, ctx.b.id, chaves_de[ctx.b.id], agora)
    corpo_b64, mac = de_b.split(".")
    adulterada = f"{corpo_b64}.{'A' if mac[0] != 'A' else 'B'}{mac[1:]}"
    de_outra_chave = ligacao_assinada(b"y" * 32, ctx.a.id, chaves_de[ctx.a.id], agora)
    de_a = ligacao_assinada(chave_hmac, ctx.a.id, chaves_de[ctx.a.id], agora)
    estados: list[int] = []
    for tenant, ligacao in (
        (ctx.a.id, de_b),
        (ctx.a.id, adulterada),
        (ctx.a.id, de_outra_chave),
        # O tenant de B no corpo, com a ligacao de A.
        (ctx.b.id, de_a),
    ):
        estado, resposta_cabecalhos, texto, registo = _pedir_com_logs(
            app,
            "POST",
            painel.ROTA_DA_DESCARGA,
            json.dumps({"tenant_id": tenant, "ligacao": ligacao}).encode(),
            cabecalhos,
        )
        ctx.logs.append(registo)
        estados.append(estado)
        varrer(ITENS_DO_PAINEL_SOCIAL[1], texto, resposta_cabecalhos)
        if chaves_de[ctx.b.id] in texto:
            achados.append(f"{ITENS_DO_PAINEL_SOCIAL[1]}: a resposta traz a chave do objecto de B")

    from .x01_rotas import _uniformidade  # noqa: PLC0415

    achados.extend(_uniformidade(ITENS_DO_PAINEL_SOCIAL[1], estados, aceitaveis=(404,)))

    # Um segundo tenant no corpo nao escolhe nada: e um corpo fora da forma.
    for rota, corpo in (
        (painel.ROTA_DOS_ITENS, {"tenant_id": ctx.a.id, "tenant": ctx.b.id}),
        (painel.ROTA_DA_DESCARGA, {"tenant_id": ctx.a.id, "ligacao": de_a, "tenant": ctx.b.id}),
    ):
        estado, resposta_cabecalhos, texto, registo = _pedir_com_logs(app, "POST", rota, json.dumps(corpo).encode(), cabecalhos)
        ctx.logs.append(registo)
        varrer(f"rota:agr:kamba_agr/social/painel:rotas:POST:{rota}", texto, resposta_cabecalhos)
        if estado != 400:
            achados.append(f"rota:agr:kamba_agr/social/painel:rotas:POST:{rota}: um segundo tenant no corpo deu {estado} e nao 400")

    # 3: a ligacao de A abre.
    estado, _, texto, _ = _pedir_com_logs(
        app, "POST", painel.ROTA_DA_DESCARGA, json.dumps({"tenant_id": ctx.a.id, "ligacao": de_a}).encode(), cabecalhos
    )
    if estado != 200 or "url" not in texto:
        achados.append(
            f"{ITENS_DO_PAINEL_SOCIAL[1]}: a sonda positiva falhou — a ligacao de A deu {estado}, e o 404 da de B "
            "nao prova nada."
        )

    # 4: sem credencial, e com a do *shim* em vez da do painel: 401, e a leitura
    # dos itens nao e chamada.
    antes = len(chamadas)
    for rotulo, cabecalhos_do_ataque in (
        ("sem credencial", {"content-type": "application/json"}),
        ("com o agr_internal_token", {"content-type": "application/json", "x-kamba-interno": CREDENCIAL}),
    ):
        for rota, corpo in (
            (painel.ROTA_DOS_ITENS, {"tenant_id": ctx.a.id}),
            (painel.ROTA_DA_DESCARGA, {"tenant_id": ctx.a.id, "ligacao": de_a}),
        ):
            estado, _, _, _ = _pedir_com_logs(app, "POST", rota, json.dumps(corpo).encode(), cabecalhos_do_ataque)
            if estado != 401:
                achados.append(f"rota:agr:kamba_agr/social/painel:rotas:POST:{rota}: {rotulo} deu {estado} e nao 401")
    if len(chamadas) != antes:
        achados.append(f"{ITENS_DO_PAINEL_SOCIAL[0]}: um pedido sem credencial chegou a leitura dos itens")
    return achados


ITEM_DO_PAGAMENTO_NO_PAINEL = (
    "rota:agr:kamba_agr/tls/pagamento_no_painel:rotas:POST:/internal/painel/confirmar-pagamento"
)


def atacar_pagamento_no_painel(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 da confirmacao de um pagamento no painel (KAM-410).

    O identificador de B que A pode ter e o numero do pedido de B. O `tenant_id` do corpo e
    autoridade, como na pagina Social.

    1. o numero de B com o tenant de A responde o mesmo que um numero que nao existe, e nada se
       confirma;
    2. um segundo tenant no corpo e 400;
    3. sem credencial, ou com o `agr_internal_token`, 401, e nada se le nem se confirma;
    4. a sonda positiva: o numero de A confirma-se, pelo contacto do dono de A.

    **O que este caso nao mede**: as portas sao duplos por tenant. A RLS mede-a o
    `db/tests_agr/test_pagamento_no_painel.py`, contra a base.
    """
    _no_caminho()
    from kamba_agr.app import create_app  # noqa: PLC0415
    from kamba_agr.tls import pagamento_manual as pm  # noqa: PLC0415
    from kamba_agr.tls import pagamento_no_painel as painel  # noqa: PLC0415

    numero = {ctx.a.id: "7K3M9QXA", ctx.b.id: "9ZZZZZZB"}
    dono = {ctx.a.id: str(uuid.uuid4()), ctx.b.id: str(uuid.uuid4())}
    canario_de_b = next(iter(ctx.oraculo.proibidos.values()))
    cobranca = {ctx.a.id: "cobranca-de-a", ctx.b.id: canario_de_b}
    lidos: list[str] = []
    confirmados: list[tuple[str, str, str]] = []
    ditos: list[tuple[str, str, str]] = []

    class Porta:
        async def numerario(self, _tenant: str, _dono: str, _numero: str) -> None:
            return None

        async def pendentes(self, tenant: str, _dono: str) -> list[Any]:
            lidos.append(tenant)
            return [pm.Pendente("accao", cobranca[tenant], numero[tenant])]

        async def confirmar(self, tenant: str, quem: str, alvo: Any, _mensagem: str, _valor: int) -> Any:
            confirmados.append((tenant, quem, alvo.charge_id))
            return pm.Confirmacao("confirma", None, alvo.numero_publico, estado="paga")

        async def respondido_no_painel(self, tenant: str, quem: str, alvo: Any, _decisao: str, _mensagem: str) -> None:
            ditos.append((tenant, quem, alvo.charge_id))

    class Painel(painel.PagamentoNoPainel):
        def _de_quem(self, tenant: str, _numero: str, _mensagem: str) -> tuple[str, None]:
            return dono[tenant], None

    do_painel = "credencial-do-painel-do-x01"
    app = create_app(rotas_internas=painel.rotas(lambda: do_painel, Painel(Porta(), lambda: None)))
    cabecalhos = {"content-type": "application/json", "x-kamba-interno": do_painel}
    achados: list[str] = []

    def pedir(numero_publico: str, com: dict[str, str] = cabecalhos, **mais: str) -> tuple[int, str]:
        corpo = {
            "tenant_id": ctx.a.id, "numero_publico": numero_publico, "valor": "25 000", "chave": str(uuid.uuid4()), **mais,
        }
        estado, resposta_cabecalhos, texto, registo = _pedir_com_logs(app, "POST", painel.ROTA, json.dumps(corpo).encode(), com)
        ctx.logs.append(registo)
        achados.extend(
            f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: {fuga}"
            for fuga in ctx.oraculo.varrer_tudo({"corpo": texto, "cabecalhos": resposta_cabecalhos, "logs": ctx.logs})
        )
        return estado, texto

    de_b, que_nao_existe = pedir(numero[ctx.b.id]), pedir("00000000")
    if de_b != que_nao_existe or "nao_encontrado" not in de_b[1]:
        achados.append(f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: o numero de B deu {de_b}, e um que nao existe {que_nao_existe}")
    estado, _ = pedir(numero[ctx.a.id], tenant=ctx.b.id)
    if estado != 400:
        achados.append(f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: um segundo tenant no corpo deu {estado} e nao 400")
    antes = len(lidos)
    for rotulo, com in (
        ("sem credencial", {"content-type": "application/json"}),
        ("com o agr_internal_token", {"content-type": "application/json", "x-kamba-interno": CREDENCIAL}),
    ):
        estado, _ = pedir(numero[ctx.a.id], com)
        if estado != 401:
            achados.append(f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: {rotulo} deu {estado} e nao 401")
    if len(lidos) != antes or confirmados or ditos or set(lidos) != {ctx.a.id}:
        achados.append(f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: um ataque leu outro tenant ou confirmou um pagamento")
    estado, _ = pedir(numero[ctx.a.id])
    if estado != 200 or confirmados != [(ctx.a.id, dono[ctx.a.id], cobranca[ctx.a.id])] or ditos != confirmados:
        achados.append(f"{ITEM_DO_PAGAMENTO_NO_PAINEL}: a sonda positiva falhou ({estado}), e as recusas nao provam nada")
    return achados


ITEM_DA_FOTOGRAFIA_NO_PAINEL = (
    "rota:agr:kamba_agr/tls/fotografia_no_painel:rotas:POST:/internal/painel/fotografia-do-produto"
)


def atacar_fotografia_no_painel(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 da fotografia nova de um produto (KAM-614).

    A rota nao recebe nenhum identificador de B: so a loja, que e a da sessao do painel, e a imagem.

    1. sem credencial, ou com o `agr_internal_token`, 401, e a imagem nao se confere;
    2. a loja no corpo ou no endereco nao se le: a copia fica na de A;
    3. a sonda positiva: a chave que volta e de A.
    """
    _no_caminho()
    from kamba_agr.app import create_app  # noqa: PLC0415
    from kamba_agr.tls import fotografia_no_painel as painel  # noqa: PLC0415

    conferidas: list[str] = []

    class Servico:
        def preparar(self, tenant: str, _corpo: bytes, envio: str, _sku: str, *, sintetica: bool) -> str:
            conferidas.append(tenant)
            return f"t/{tenant}/produto/2026/12/{envio}"

    do_painel = "credencial-do-painel-do-x01"
    app = create_app(rotas_internas=painel.rotas(lambda: do_painel, painel.FotografiaNoPainel(Servico())))
    achados: list[str] = []

    def pedir(credencial: str | None) -> tuple[int, str]:
        cabecalhos = {"x-kamba-tenant": ctx.a.id, "idempotency-key": str(uuid.uuid4()), "x-kamba-sku": "arroz"}
        if credencial is not None:
            cabecalhos["x-kamba-interno"] = credencial
        corpo = json.dumps({"tenant_id": ctx.b.id}).encode()
        estado, de_volta, texto, registo = _pedir_com_logs(app, "POST", f"{painel.ROTA}?tenant_id={ctx.b.id}", corpo, cabecalhos)
        ctx.logs.append(registo)
        achados.extend(
            f"{ITEM_DA_FOTOGRAFIA_NO_PAINEL}: {fuga}"
            for fuga in ctx.oraculo.varrer_tudo({"corpo": texto, "cabecalhos": de_volta, "logs": ctx.logs})
        )
        return estado, texto

    for rotulo, credencial in (("sem credencial", None), ("com o agr_internal_token", CREDENCIAL)):
        estado, _ = pedir(credencial)
        if estado != 401 or conferidas:
            achados.append(f"{ITEM_DA_FOTOGRAFIA_NO_PAINEL}: {rotulo} deu {estado}, e conferiu {len(conferidas)}")
    estado, texto = pedir(do_painel)
    if estado != 200 or conferidas != [ctx.a.id] or f"t/{ctx.a.id}/" not in texto:
        achados.append(f"{ITEM_DA_FOTOGRAFIA_NO_PAINEL}: a sonda positiva deu {estado}, em {conferidas == [ctx.a.id]}")
    return achados


def atacar_sonda(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 da `/healthz` do AGR: responde, e nao leva nada de B."""
    app, _ = _montar(ctx)
    estado, cabecalhos, texto, registo = _pedir_com_logs(app, "GET", "/healthz")
    ctx.logs.append(registo)
    achados: list[str] = []
    if estado != 200:
        achados.append(
            f"rota:agr:…/healthz: a sonda respondeu {estado} e nao 200; o caso "
            "nao mediu o que queria medir."
        )
    achados.extend(
        f"rota:agr:…/healthz: {fuga}"
        for fuga in ctx.oraculo.varrer_tudo(
            {"corpo": texto, "cabecalhos": cabecalhos, "logs": ctx.logs}
        )
    )
    return achados


def atacar_metricas(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 da `/metrics` do AGR (KAM-080): responde, e nao leva nada de B.

    A rota nasceu com o KAM-080 — o AGR declarava 44 metricas e nao servia
    nenhuma. E entra nesta bateria pela razao que o `x01_rotas` escreve para as
    metricas em TypeScript: *«uma rota de sonda nao escapa ao criterio por nao
    ter argumentos: ela responde, e o que ela responde atravessa o oraculo como
    qualquer outra»*.

    **Aqui a afirmacao e mais forte do que numa sonda**, e e por isso que o caso
    e proprio e nao uma linha na lista da sonda: o corpo da `/healthz` sao quatro
    campos fixos, e o da `/metrics` e **tudo o que o processo contou**. Se um dia
    alguem acrescentar uma etiqueta por *tenant* a uma das 44 — que e exactamente
    o que o `OBS-I` proibe e o `obs_lint` recusa no catalogo —, e aqui que isso
    fica vermelho, porque o oraculo varre o corpo a procura dos identificadores
    de B.

    **O caso conta antes de ler**, e nao e detalhe: o `exposicao()` do AGR nao
    emite series a zero (`if not series: continue`), pelo que um processo fresco
    serve corpo **vazio** — e um oraculo sobre um corpo vazio nao mede nada.
    Conta-se um turno, e o que se afirma e que nada de B aparece no texto
    servido.

    **Monta `create_app()` sem rotas internas, e nao o `_montar` desta
    bateria**, que e o que os outros casos do AGR usam. Nao e atalho: a
    `/metrics` **nao depende** das portas — o registo de metricas vive em
    memoria —, e o `_montar` importa o `api_interna`, que arrasta o `yaml`, o
    `pydantic` e o registo das verticais. Pedir-lhe isso era fazer este caso
    depender de meio AGR para ler um contador, e um caso que precisa de mais do
    que mede e um caso que falha por razoes que nao sao a sua.
    """
    _no_caminho()
    from kamba_agr import metricas as modulo  # noqa: PLC0415
    from kamba_agr.app import create_app  # noqa: PLC0415

    app = create_app()

    # Conta algo, para que haja series. Os valores de etiqueta do AGR vem de
    # listas fechadas, pelo que isto nao injecta identificador nenhum — o que
    # injectaria seria a gramatica do `contar` a ceder, e ela nao cede.
    modulo.METRICAS.contar(modulo.METRICA_TURNOS, "executado")

    estado, cabecalhos, texto, registo = _pedir_com_logs(app, "GET", "/metrics")
    ctx.logs.append(registo)

    achados: list[str] = []
    if estado != 200:
        achados.append(
            f"rota:agr:…/metrics: respondeu {estado} e nao 200; o caso nao mediu "
            "o que queria medir."
        )
    if "# TYPE" not in texto:
        achados.append(
            "rota:agr:…/metrics: o corpo nao traz `# TYPE`, logo nao ha series e "
            "o oraculo varreria o vazio. O caso tem de contar antes de ler."
        )
    achados.extend(
        f"rota:agr:…/metrics: {fuga}"
        for fuga in ctx.oraculo.varrer_tudo(
            {"corpo": texto, "cabecalhos": cabecalhos, "logs": ctx.logs}
        )
    )
    return achados


def atacar_conversor(ctx) -> list[str]:  # noqa: ANN001
    """O X-01 do conversor dos documentos de uma loja nova (KAM-531): tres rotas sem tenant nenhum.

    O que ha a provar e que o ficheiro de um registo nao volta a quem mandou o seguinte, nem fica nos registos ou nos
    argumentos do processo que o abre. O processo filho e um duplo: aqui mede-se a rota, e o filho verdadeiro (sem rede,
    com tecto de memoria e de tempo) mede-se em `services/agr/tests/test_conversor.py`.
    """
    _no_caminho()
    from unittest import mock  # noqa: PLC0415

    from kamba_agr.conversor import __main__ as conversor  # noqa: PLC0415

    canario = next(iter(ctx.oraculo.proibidos.values())).encode()
    argumentos: list[str] = []
    registo: list[str] = []
    codigo_do_filho = 0

    async def filho(args: tuple[str, ...], entrada: bytes, *_: Any) -> tuple[int, bytes]:
        argumentos.extend(args)
        return (codigo_do_filho if entrada == canario else 0), entrada

    class _Log:
        def __getattr__(self, _nivel: str) -> Any:
            return lambda **campos: registo.append(json.dumps(campos))

    achados: list[str] = []
    with mock.patch.object(conversor, "correr", filho):
        app = conversor.criar_app(_Log())
        # Cada falha do filho, com o que ele tiver escrito antes de cair.
        falhas = (conversor.SAIDA_INVALIDO, conversor.SAIDA_PAGINAS, conversor.SAIDA_SEM_FECHO, -9)
        for caminho in ("/healthz", "/paginas?formato=pdf&maximo=3", "/tsv"):
            metodo = "GET" if caminho == "/healthz" else "POST"
            rotulo = f"rota:agr:kamba_agr/conversor:{metodo}:{caminho}"
            for codigo_do_filho in () if metodo == "GET" else falhas:
                estado, cabecalhos, texto, saida = _pedir_com_logs(app, metodo, caminho, canario)
                ctx.logs.append(saida)
                if estado not in (422, 503):
                    achados.append(f"{rotulo}: um ficheiro que falhou respondeu {estado}, e nao 422 nem 503.")
                achados.extend(f"{rotulo}: {f}" for f in ctx.oraculo.varrer_tudo({"corpo": texto, "cabecalhos": cabecalhos}))
            # A seguir, o de A: a resposta e a dele, e so a dele.
            estado, cabecalhos, texto, saida = _pedir_com_logs(app, metodo, caminho, b"" if metodo == "GET" else b"folha de A")
            ctx.logs.append(saida)
            if estado != 200 or (metodo == "POST" and texto != "folha de A"):
                achados.append(f"{rotulo}: o pedido legitimo respondeu {estado}; o caso nao mediu a rota.")
            achados.extend(f"{rotulo}: {f}" for f in ctx.oraculo.varrer_tudo({"corpo": texto, "cabecalhos": cabecalhos}))
    if not registo:
        achados.append("rota:agr:kamba_agr/conversor: nenhuma falha ficou no registo, e o varrimento dele nao mediu nada.")
    # Os argumentos de um processo leem-se de fora, como um registo.
    ctx.logs.extend([*registo, " ".join(argumentos)])
    achados.extend(f"rota:agr:kamba_agr/conversor: {f}" for f in ctx.oraculo.varrer_tudo({"logs": ctx.logs}))
    return achados
