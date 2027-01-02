"""Os nos do grafo do dono: os quatro proprios, e a tabela com os reutilizados.

## Doze importados, quatro escritos

Os doze do `NOS_REUTILIZADOS` vem do `verticais/vendedor/nos.py` tal como
estao: importam-se, nao se copiam nem se envolvem. Os quatro deste ficheiro sao
os que o §5.4 poe na coluna do que e **proprio** — o texto de persona
(`compose`, `safe_reply`, `ask_repeat`) — e a decisao da intencao (`classify`),
porque as intencoes do dono nao sao as de um cliente.

**As `Dependencias` sao as do Vendedor**, pela razao que o `nos.py` de Servicos
escreveu: doze nos recebem aquele tipo, e um tipo proprio era um adaptador por
no. O que muda por persona — a `persona` e a `tools_permitidas` — sao campos,
vindos do `registry/dono.yaml` pelo `grafos.compilar`, como nas verticais.

## O catalogo (KAM-119)

As quatro tools do modulo `catalogo` estao ligadas, e a conversa delas e o
`catalogo.py` deste pacote: o `classify` da as intencoes `modulos` (palavras do
catalogo) e `catalogo` (um botao do catalogo, uma foto, uma referencia `PRD-…`,
ou uma resposta a um rascunho a espera), e as duas vao ao `confirm`, como a
resposta a um orcamento. Num tenant sem o modulo, as tools recusam no passo 2 e
o dono e avisado. **Nenhum texto deste ficheiro leva digitos** (o
`_resposta_estatica` nao passa pelo validador), e ha ensaio que o mede.

## O botao chega; o texto ainda nao

O `id` de um botao chega ao estado pelo `agent_invocation.botao` (KAM-211), e o
`confirm` — o quinto no proprio — chama o portao das accoes sensiveis
(`kamba_agr/dono/accoes.py`) com ele. **O texto continua a nao chegar** (o
`estado_inicial` nasce com `messages: []`, decisao do KAM-186): as regras do
`classify` leem a janela `messages` como todas as verticais, e no processo um
turno de texto do dono cai em `outro` pela mesma razao que o de um cliente.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final, NamedTuple

from ...dono import accoes
from ...tls import orcamento as orcamento_repo
from ...tls import (
    confirmacoes_paradas,
    dono_novo,
    pagamento_manual,
    pagamentos_incompletos,
    resposta_no_painel,
    segunda_pessoa,
)
from ...tls.erros import (
    ENTITLEMENT_DENIED,
    LIMIT_EXCEEDED,
    NOT_FOUND,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...estado import ENTRADA_SEM_TEXTO
from ...saida import AVISOS_ENTREGUES, OPCAO_VER_O_MENU
from ..vendedor.apoio import (
    Dependencias,
    MOTIVO_PEDIDO,
    _invocar,
    _resposta_estatica,
    _texto_do_cliente,
)
from ..vendedor.entrada import guard_in, ingest, stt
from ..vendedor.envio import (
    botoes_seguros_da_guarda,
    guard_out,
    send,
    texto_seguro_da_guarda,
    validate,
    _primeiro_turno,
)
from ..vendedor.leitura import _texto_do_turno, frase_limpa, pede_o_menu
from ..vendedor.menu import so_saudou
from ..vendedor.passagem import (
    draft_prepare,
    draft_wait,
    handoff_close,
    handoff_prepare,
    handoff_wait,
)
from ..vendedor.pesquisa import tools_info
from ..vendedor.resposta import _blocos_dos_dados
from ..vendedor.textos import BOTAO_HUMANO, MSG_SO_TEXTO
from ...orcamento import regras
from ...orcamento.regras import NOME_NEUTRO
from . import aprovacao
from . import catalogo
from . import social
from .arestas import INTENCOES

#: As tools do Assistente do Dono, pela ordem do `registry/dono.yaml`. So para
#: os ensaios e para quem compile o grafo sem o registo: o processo usa as do
#: registo, pelo `grafos.compilar`.
TOOLS_DO_DONO: Final = (
    "get_store_info",
    "create_product_draft",
    "ask_missing_fields",
    "publish_product",
    "get_catalog_status",
    "submit_quote",
    # KAM-121: o modulo `social`.
    "get_brand_profile",
    "update_brand_profile",
    "generate_calendar",
    "generate_caption",
    # KAM-122: a arte, a aprovacao, a rejeicao e a entrega ao dono.
    "generate_art",
    "request_approval",
    "approve_content",
    "reject_content",
    "deliver_content",
)

#: As palavras que decidem cada intencao, **pela ordem em que correm**: «quero
#: falar com uma pessoa sobre o catalogo» e um pedido de humano. Sem acentos —
#: o texto compara-se sem eles.
REGRAS_DE_INTENCAO: Final = (
    ("humano", ("falar com uma pessoa", "falar com alguem", "atendente", "humano")),
    ("info_loja", ("horario", "onde fica", "morada", "endereco", "aberto")),
    # KAM-220. **Antes do `modulos`**, que tem «preco»: «que pedidos de
    # orcamento tenho?» e uma pergunta pelos pendentes, e nao pelo catalogo.
    ("orcamento", ("orcamento", "pendente", "proposta")),
    # KAM-121. **Depois** do humano, da informacao da loja e do orcamento
    # («o horario que esta no facebook» e informacao, «pendentes do instagram»
    # sao orcamentos) e **antes** do `modulos`, que tem «publica»: «publica no
    # instagram» nao e um produto. A lista e a do `social.PALAVRAS_DO_SOCIAL`,
    # por palavra (ver o `intencao_por_regras`). KAM-237: **ou um pedido de
    # publicacao** (um verbo e uma rede, `social.pede_publicacao`), que nomeie o
    # catalogo ou nao: «partilha o catalogo no status» e do social.
    ("social", social.e_do_social),
    (
        "modulos",
        (
            "produto",
            "catalogo",
            "publica",
            "artigo",
            "preco",
            "stock",
            "foto",
            "rascunho",
            "campos",
        ),
    ),
)


def _sem_acentos(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


#: As palavras com que o dono responde a confirmacao sem escrever o valor.
#: Comparam-se sem acentos.
_FALA_DO_PAGAMENTO: Final = re.compile(
    r"\b(?:pag\w*|confirm\w*|receb\w*|caiu|entrou|sim|ok|certo)\b"
)


def intencao_por_regras(texto: str) -> str | None:
    """A intencao pelas palavras, ou `None` se nenhuma regra decidir."""
    limpo = _sem_acentos(texto)
    for intencao, palavras in REGRAS_DE_INTENCAO:
        if callable(palavras):
            # Le o texto com os acentos: o «pôr» so e verbo com eles.
            if palavras(texto):
                return intencao
            continue
        if any(palavra in limpo for palavra in palavras):
            return intencao
    return None


def _botao_do_turno(estado: Mapping[str, Any]) -> str:
    """O `id` do botao deste turno: o `botao` do estado (KAM-211), e so num turno
    `interactive`. **Nunca o texto da janela**: a janela acumula as mensagens de
    turnos anteriores pelo *checkpoint*, e um `confirm:{uuid}` escrito antes
    valia como toque num `interactive` sem `botao` — o «texto que imita um
    botao» do criterio (achado 2 da revisao adversarial do KAM-211)."""
    if estado.get("input_kind") != "interactive":
        return ""
    botao = estado.get("botao")
    return botao if isinstance(botao, str) else ""


#: «ajuda» e «opcoes», com ou sem «por favor». O «menu» le-o o `pede_o_menu` do cliente.
_PEDE_AJUDA: Final = re.compile(r"^(?:(?:quero|preciso de|ver|mostra|mostre) )*(?:as )?(?:ajuda|opcoes)(?: por favor)?$")
#: «bom dia, menu», «qual é o menu?».
_ANTES_DO_MENU: Final = re.compile(r"^(?:(?:ola|oi|bom dia|boa tarde|boa noite|qual e|abre) )+")


def pediu_o_menu(estado: Mapping[str, Any]) -> bool:
    """Se o dono pediu um menu, por escrito ou num «Ver o menu» que ainda tem na conversa (KAM-632)."""
    botao = _botao_do_turno(estado)
    if botao:
        return botao == OPCAO_VER_O_MENU
    texto = _ANTES_DO_MENU.sub("", frase_limpa(_texto_do_turno(estado)))
    return pede_o_menu(texto) or _PEDE_AJUDA.match(texto) is not None


# ---------------------------------------------------------------- o classify


def classify(deps: Dependencias):
    """Transicoes 11 a 14: a intencao. Regras primeiro, modelo so se preciso.

    **Nenhuma intencao chama uma tool de escrita**: um texto («sim», «confirmo,
    podes publicar») nunca confirma nada — so o botao `confirm:{action_id}` do
    mesmo contacto, e isso e o `dono/accoes.py`, fora do grafo. As leituras
    do catalogo (KAM-119) decidem so se ha um rascunho a espera de resposta.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        botao = _botao_do_turno(estado)
        # **So a forma de um botao `confirm:{uuid}` da a intencao `confirmar`**,
        # e so num turno `interactive`: um texto com a mesma forma nao passa
        # pelo `_botao_do_turno` (KAM-211, «texto que imita um botao»).
        if accoes.accao_do_botao(botao) is not None:
            return {"intent": "confirmar"}
        if botao == BOTAO_HUMANO:
            return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
        if pediu_o_menu(estado):
            # KAM-632. Antes do resto: com um rascunho ou o perfil a meio, «menu» lia-se como a resposta.
            pendentes = _primeiro_turno(estado) and await _ha_pendentes(deps, estado)
            return {"intent": "orcamento" if pendentes else "outro"}
        texto = _texto_do_cliente(estado)
        if await aprovacao.e_resposta(deps, estado, botao, texto):
            # KAM-432: o botao do aviso, ou «aceitar» e o numero do pedido.
            return {"intent": aprovacao.INTENCAO}
        if catalogo.e_do_catalogo(estado, texto):
            # KAM-119: um botao do catalogo, uma foto, ou uma referencia `PRD-…`.
            return {"intent": "catalogo"}
        if social.e_comando_social(estado, texto) and intencao_por_regras(texto) != "humano":
            # KAM-121: um botao do social, uma referencia `SOC-…`, um comando
            # exacto («IDEIAS», «NOVA») ou a edicao de um campo («FACTOS: …»).
            # As palavras das redes vao pelas regras, depois do orcamento (achado
            # I6 da revisao). Um pedido de humano ganha.
            return {"intent": "social"}
        if await _e_recusa(deps, estado, texto):
            # KAM-403: «nao recebi», e so isso, responde ao pagamento que o cliente declarou.
            return {"intent": "confirmar_pagamento"}
        lida = pagamento_manual.ler_mensagem_do_dono(texto)
        if lida is not None and await _ha_pagamentos(deps, estado):
            # KAM-318, decisao 3 do fundador: **a mensagem que e so um valor (ou
            # o numero do pedido e o valor) responde a confirmacao de pagamento
            # pendente**, sem LLM, e antes do orcamento — que tambem le um valor.
            # Sem nenhuma pendente, segue o fluxo de sempre.
            return {"intent": "confirmar_pagamento"}
        if lida is not None and lida[0] is None and await _repete_o_painel(deps, estado):
            # KAM-525: o dono respondeu no painel, e o valor repete essa resposta.
            return {"intent": "confirmar_pagamento"}
        # KAM-401: com o numero de um pedido em numerario, vai la mesmo sem pendente: quem
        # recebe o dinheiro e que o diz.
        if await _fala_de_numerario(deps, estado, texto) is not None:
            return {"intent": "confirmar_pagamento"}
        if (
            _FALA_DO_PAGAMENTO.search(_sem_acentos(texto))
            and intencao_por_regras(texto) is None
            and await _ha_pagamentos(deps, estado)
        ):
            # Da demo de staging: com uma confirmacao pendente, «sim, esta pago»
            # nao e um valor e ia ao fora de ambito. Vai ao no do pagamento, que
            # pede o valor de novo; nunca confirma por palavras.
            return {"intent": "confirmar_pagamento"}
        if e_resposta_de_orcamento(texto):
            # KAM-220. **Antes das palavras e do modelo**: um valor escrito pelo
            # dono e a resposta a um pedido, e um classificador aqui era um
            # modelo a decidir se um numero e um preco.
            #
            # KAM-119: **sem referencia `ORC-…`, sem pedido de orcamento a
            # espera e com um rascunho do catalogo a espera de resposta**, o
            # valor e o preco desse rascunho — vai ao eco, e nao se grava.
            partes = _partes_da_resposta(texto)
            if (
                partes.referencia is None
                # Com condicoes e um orcamento, e nunca o preco de um rascunho
                # (achado 11 da revisao): o catalogo lia o texto todo como valor.
                and partes.condicoes is None
                and partes.erro is None
                and not await _ha_orcamento_por_responder(deps, estado)
                and await catalogo.ha_resposta_a_dar(deps, estado)
            ):
                return {"intent": "catalogo"}
            return {"intent": "responder_orcamento"}
        intencao = intencao_por_regras(texto)
        if (
            intencao != "humano"
            and catalogo.regras.parece_resposta(texto)
            and await social.perfil_a_meio(deps, estado)
            and not await catalogo.ha_resposta_a_dar(deps, estado)
        ):
            # KAM-121: **com o perfil de marca a meio, uma resposta e resposta**,
            # antes das palavras e do classificador (achado I4 da revisao):
            # «prefiro publicar segunda as 18h» ia ao catalogo por ter «publica»,
            # «horario: de segunda a sexta» a informacao da loja, «produtos de
            # beleza» ao catalogo. Nunca um cumprimento nem uma pergunta
            # (`parece_resposta`), nunca um pedido de humano, e um rascunho do
            # catalogo a espera de resposta responde-se primeiro. A leitura custa
            # uma linha de `tool_audit` por turno destes, e num tenant sem o
            # modulo e um `ENTITLEMENT_DENIED` — o preco do catalogo, outra vez.
            return {"intent": "social"}
        if intencao is None and deps.classificador is not None:
            escolhida = deps.classificador(texto)
            # Um valor fora da lista **nao** entra no estado: o `r_intent`
            # mandava-o a `other` de qualquer maneira.
            intencao = escolhida if escolhida in INTENCOES else None
        resolvida = intencao or "outro"
        if resolvida == "outro" and _primeiro_turno(estado) and await _ha_pendentes(deps, estado):
            # KAM-220, criterio 2 do KAM-123: **os pendentes aparecem na
            # primeira mensagem do dono**, que e quase sempre um cumprimento.
            # So no lugar do `outro`: um pedido de humano, de informacao ou do
            # catalogo continua a ser respondido pelo que e.
            resolvida = "orcamento"
        if (
            resolvida == "outro"
            and catalogo.regras.parece_resposta(texto)
            and await catalogo.ha_resposta_a_dar(deps, estado)
        ):
            # KAM-119: o dono a responder as perguntas de um rascunho («camisa
            # polo», «azul») nao tem palavra que o diga. So no lugar do `outro`,
            # e **nunca** um cumprimento ou uma pergunta (achado 3 da revisao):
            # «bom dia» ia parar a `entrega`. A leitura custa uma linha de
            # `tool_audit` por turno destes, e num tenant sem o modulo e um
            # `ENTITLEMENT_DENIED` — o preco de nao guardar estado proprio.
            resolvida = "catalogo"
        if resolvida == "outro" and await aprovacao.fala_dos_pendentes(deps, estado, _sem_acentos(texto)):
            # KAM-432: um «sim» sem numero mostra os pedidos por aceitar, e nao aceita nenhum.
            resolvida = aprovacao.INTENCAO
        delta: dict[str, Any] = {"intent": resolvida}
        if resolvida == "humano":
            delta["handoff_motivo"] = MOTIVO_PEDIDO
        return delta

    return no


#: Uma referencia `ORC-…` no texto do dono: oito das dezasseis letras do
#: `regras.referencia_interna`, sem distinguir maiusculas.
_REFERENCIA_NO_TEXTO: Final = re.compile(r"\bORC-([A-HJ-NP-R]{8})\b", re.IGNORECASE)

#: Sem referencia, so e resposta um valor com algarismos ou com o multiplicador
#: (achado 10 da revisao): «dois» ou «uma» sozinhos sao conversa, e nao um preco.
_FORMA_DE_VALOR: Final = re.compile(r"\d|\bmil\b|\bmilh", re.IGNORECASE)

#: As palavras de ligacao que o dono escreve a volta do valor e que o *parser*
#: do KAM-123 nao tem de ler: «120 mil para o ORC-…», «ORC-…: 120 mil».
_LIGACAO: Final = re.compile(r"\b(?:para|pro|o|do|ao|pedido|referencia|ref)\b|[:;,\-]", re.IGNORECASE)


#: A marca que separa o valor das condicoes (KAM-230). **Decisao do fundador de
#: 2026-11-20, opcao A**: o dono escreve «Condições:», com ou sem acento e sem
#: distinguir maiusculas, e o que vem antes e o valor, e o que vem depois sao as
#: condicoes. Recusadas a mudanca de linha (B), que uma quebra acidental mudava
#: de sentido, e a separacao automatica (C), que era adivinhar onde acaba o valor.
_MARCA_DAS_CONDICOES: Final = re.compile(r"\bcondi[cç][oõ]es\s*:", re.IGNORECASE)

#: As duas formas de escrever mal a marca: duas vezes, ou sem nada a seguir.
CONDICOES_REPETIDAS: Final = "condicoes_repetidas"
CONDICOES_VAZIAS: Final = "condicoes_vazias"


class _Resposta(NamedTuple):
    """A resposta do dono partida: a referencia, o texto do valor, as condicoes.

    `erro` e um de `CONDICOES_REPETIDAS` ou `CONDICOES_VAZIAS` quando a marca esta
    mal escrita; entao o valor e as condicoes nao contam, e nada vai a tool.
    """

    referencia: str | None
    valor: str
    condicoes: str | None = None
    erro: str | None = None


def _partes_da_resposta(texto: str) -> _Resposta:
    """A referencia, o texto do valor e as condicoes, separados pela marca.

    **O valor e o que vem antes da marca, e so ele passa pelas palavras de
    ligacao e pelo *parser***: as condicoes ficam como o dono as escreveu, e quem
    as le e a guarda do KAM-033 e o `screen`. A referencia `ORC-…` tira-se do
    texto inteiro, dos dois lados: e um identificador para o sistema, e nao
    conteudo para o cliente.
    """
    # NFC antes de procurar a marca (achado 9 da revisao): «Condições» composta
    # por letra e acento combinante nao casava, e o texto ia ao modelo.
    texto = unicodedata.normalize("NFC", texto)
    achada = _REFERENCIA_NO_TEXTO.search(texto)
    referencia = f"ORC-{achada.group(1).upper()}" if achada else None
    sem_referencia = _REFERENCIA_NO_TEXTO.sub(" ", texto)
    pedacos = _MARCA_DAS_CONDICOES.split(sem_referencia)
    antes = pedacos[0]
    if len(pedacos) > 1:
        # O ponto que fecha a frase do valor antes da marca («120 mil.
        # Condições: …») e pontuacao, e nao parte do valor: o *parser* lia
        # «120 mil.» como ambiguo. Um so, e so com a marca.
        antes = antes.rstrip()
        antes = antes[:-1] if antes.endswith(".") else antes
    valor = " ".join(_LIGACAO.sub(" ", antes).split())
    if len(pedacos) > 2:
        return _Resposta(referencia, valor, erro=CONDICOES_REPETIDAS)
    if len(pedacos) == 2:
        condicoes = " ".join(pedacos[1].split())
        if not condicoes:
            return _Resposta(referencia, valor, erro=CONDICOES_VAZIAS)
        return _Resposta(referencia, valor, condicoes)
    return _Resposta(referencia, valor)


def e_resposta_de_orcamento(texto: str) -> bool:
    """Se o texto do dono e a resposta a um pedido: uma referencia, ou um valor so.

    **Um valor so**: o mesmo *parser* deterministico que o `submit_quote` usa, e
    nao uma pergunta ao modelo. «120 mil» e uma resposta; «quanto vendi hoje?»
    nao e, e segue o caminho de sempre.
    """
    partes = _partes_da_resposta(texto)
    if partes.referencia is not None:
        return True
    if not _FORMA_DE_VALOR.search(partes.valor):
        return False
    try:
        regras.ler_valor_do_dono(partes.valor)
    except regras.ValorRecusadoError:
        return False
    return True


async def _qual_pedido(
    deps: Dependencias, estado: Mapping[str, Any], referencia: str | None
) -> tuple[str | None, list[orcamento_repo.Pendente], bool]:
    """A referencia `ORC-…` a que a resposta se refere, ou `None` se nao der para saber.

    Com ela, os pedidos entre que escolher, e se pode haver outros fora da lista.

    Com referencia escrita, e essa: quem a resolve **dentro do tenant** e o
    executor do `submit_quote`, e uma de outro tenant ou inventada da
    `NOT_FOUND`. Sem ela, **so** se houver um pedido a espera e um so: com dois,
    a resposta ia para o cliente errado, e o dono escolhe pela referencia.
    """
    if referencia is not None:
        return referencia, [], False
    ler = getattr(deps.orcamentos, "pendentes", None)
    if ler is None:
        return None, [], False
    # **O filtro antes de contar, e a lista inteira** (achado 4 da revisao): com
    # um `LIMIT 2` antes do filtro, um `aguarda_janela` mais novo tirava um dos
    # dois `pedido` da conta, e a resposta ia para o outro. Uma lista cortada
    # pelo limite tambem nao decide: pode haver outro a espera fora dela.
    lidos = await ler(estado["tenant_id"], limite=LIMITE_DA_ESCOLHA)
    abertos = [p for p in lidos if p.estado in (regras.PEDIDO, regras.RESPONDIDO)]
    cortada = len(lidos) >= LIMITE_DA_ESCOLHA
    return (abertos[0].referencia if len(abertos) == 1 and not cortada else None), abertos, cortada


async def _ha_orcamento_por_responder(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Ha um orcamento que espere um valor? Uma proposta a espera da janela do cliente nao espera nenhum (KAM-636)."""
    try:
        _, abertos, cortada = await _qual_pedido(deps, estado, None)
    except Exception:  # noqa: BLE001 — como o `_ha_pendentes`: uma leitura que falha nao rebenta o turno
        return False
    return bool(abertos) or cortada


def _referencias(abertos: Sequence[orcamento_repo.Pendente], cortada: bool) -> list[str]:
    linhas = [f"{p.referencia}: {p.sku}" for p in abertos[:LIMITE_DAS_REFERENCIAS]]
    return [*linhas, MSG_HA_MAIS_PEDIDOS] if cortada or len(abertos) > LIMITE_DAS_REFERENCIAS else linhas


def _sem_saber_o_pedido(deps: Dependencias, abertos: Sequence[orcamento_repo.Pendente], cortada: bool = False) -> str:
    """O que se diz a um valor que nao se sabe de que e (KAM-636): os pedidos entre que escolher, ou que nao ha nenhum.

    Pedia-se «a referencia ORC» mesmo sem nenhum orcamento aberto, e o dono nunca a tinha visto.
    """
    if abertos:
        return "\n".join((MSG_QUAL_PEDIDO, *_referencias(abertos, cortada)))
    if cortada:
        # Os que se leram nao esperam um valor, e pode haver um mais antigo que espere: nao se diz que nao ha.
        return MSG_QUAL_PEDIDO_SEM_LISTA
    # Com os incompletos ligados, o numero de um pedido e o valor registam um pagamento mesmo sem nada a espera.
    if getattr(deps.pagamentos_manuais, "incompletos", False):
        return f"{MSG_VALOR_SEM_PEDIDO} {MSG_VALOR_DE_UM_PAGAMENTO}"
    return MSG_VALOR_SEM_PEDIDO


#: Quantos abertos se leem para escolher o pedido de uma resposta sem
#: referencia. Com tantos ou mais, pede-se a referencia. *Proposta*.
LIMITE_DA_ESCOLHA: Final = 20
#: Quantas referencias cabem na pergunta: com o botao de sempre, o WhatsApp corta aos 1024 caracteres. *Proposta*.
LIMITE_DAS_REFERENCIAS: Final = 10


async def _responder_orcamento(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O texto do dono ao `submit_quote`, e o eco com o botao (KAM-220, criterio 3).

    **Pela ToolLayer**, com os oito passos do §6.1: o entitlement `orcamento`, os
    argumentos sem o tenant nem o contacto, a `tool_audit` com o *fact*
    `quote_price`. O passo 4 esta dispensado para esta tool (decisao do fundador
    de 2026-11-19, opcao C): ela **so grava**, e o que envia e o botao
    `confirm:{action_id}` que este eco leva.

    O sistema nao le o valor aqui: passa o **texto** a tool, e e o *parser* do
    KAM-123 quem o le ou o recusa.

    **As condicoes vem depois da marca «Condições:»** (KAM-230, decisao do
    fundador de 2026-11-20): vao a tool no argumento `condicoes`, e a tool passa-as
    pela guarda do KAM-033 e pelo `screen`. Uma marca repetida ou sem nada a
    seguir recusa antes de chamar a tool, e nada se grava.
    """
    partes = _partes_da_resposta(_texto_do_cliente(estado))
    if partes.erro is not None:
        return _resposta_estatica(MSG_CONDICOES_MAL_ESCRITAS)
    try:
        qual, abertos, cortada = await _qual_pedido(deps, estado, partes.referencia)
    except Exception:  # noqa: BLE001 — a base em baixo diz-se, e nao rebenta
        return _resposta_estatica(MSG_PENDENTES_INDISPONIVEIS)
    if qual is None:
        return _resposta_estatica(_sem_saber_o_pedido(deps, abertos, cortada))
    if not partes.valor:
        return _resposta_estatica(MSG_VALOR_POR_REESCREVER)
    argumentos = {"referencia": qual, "valor": partes.valor}
    if partes.condicoes is not None:
        argumentos["condicoes"] = partes.condicoes
    resultado = await _invocar(deps, estado, "submit_quote", argumentos)
    if not resultado.ok:
        return _resposta_estatica(_frase_da_recusa(resultado.error))
    resposta = _resposta_estatica(
        "\n".join((MSG_ECO, str(resultado.data["previsao"]), MSG_ECO_BOTAO))
    )
    resposta["draft"]["botoes"] = (f"confirm:{resultado.data['action_id']}",)
    return resposta


def _frase_da_recusa(erro: Any) -> str:
    codigo = getattr(erro, "codigo", "")
    detalhe = getattr(erro, "detalhe", "")
    if codigo == VALIDATION_ERROR and detalhe in regras.RECUSAS_DO_VALOR:
        return MSG_VALOR_POR_REESCREVER
    if codigo == VALIDATION_ERROR and detalhe in regras.RECUSAS_DAS_CONDICOES:
        # KAM-230: as condicoes tem frase propria; o valor estava certo.
        return MSG_CONDICOES_POR_REESCREVER
    if codigo == VALIDATION_ERROR and detalhe == orcamento_repo.FECHADO:
        return MSG_PEDIDO_FECHADO
    if codigo == NOT_FOUND:
        return MSG_PEDIDO_NAO_ENCONTRADO
    if codigo == ENTITLEMENT_DENIED:
        return MSG_SEM_MODULO_DE_ORCAMENTO
    return MSG_NAO_CONSEGUI


async def _ha_pendentes(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    ler = getattr(deps.orcamentos, "pendentes", None)
    if ler is None:
        return False
    try:
        return bool(await ler(estado["tenant_id"], limite=1))
    except Exception:  # noqa: BLE001 — uma leitura que falha nao rebenta o turno
        return False


async def _blocos_dos_pendentes(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Os blocos da lista dos pendentes e as ofertas que o `validate` precisa.

    **Nenhum valor e nenhuma quantidade**: cada pendente e a referencia `ORC-…`
    (letras) num bloco `text` e o `sku` num bloco `item` so com o `sku`, que e
    a forma que o *renderer* do KAM-032 deixa citar. A quantidade tem digitos e
    nao e *fact*: nenhum dos cinco blocos do §9.1 a leva (a divida 124), e fica
    escrita como limite no bloco do KAM-220.
    """
    ler = getattr(deps.orcamentos, "pendentes", None)
    if ler is None:
        return [{"type": "text", "text": MSG_PENDENTES_INDISPONIVEIS}], []
    try:
        pendentes = await ler(estado["tenant_id"], limite=LIMITE_DE_PENDENTES)
    except Exception:  # noqa: BLE001 — a base em baixo diz-se, e nao rebenta
        return [{"type": "text", "text": MSG_PENDENTES_INDISPONIVEIS}], []
    if not pendentes:
        return [{"type": "text", "text": MSG_SEM_PENDENTES}], []
    blocos: list[dict[str, Any]] = [{"type": "text", "text": MSG_PENDENTES}]
    ofertas: dict[str, dict[str, str]] = {}
    for pendente in pendentes:
        blocos.append({"type": "text", "text": pendente.referencia})
        blocos.append({"type": "item", "sku": pendente.sku, "show": []})
        ofertas[pendente.sku] = {
            "sku": pendente.sku,
            "nome": NOME_NEUTRO,
            "preco_tipo": "sob_consulta",
        }
    blocos.append({"type": "text", "text": MSG_COMO_RESPONDER})
    return blocos, list(ofertas.values())


#: Quantos pendentes a lista mostra, dos mais novos (o `pendentes` ordena
#: assim). *Proposta*: cabe numa mensagem do WhatsApp sem a cortar.
LIMITE_DE_PENDENTES: Final = 5


# ---------------------------------------------------------------- o confirm


def confirm(deps: Dependencias):
    """Transicoes 33 -> 34 (KAM-211): o botao `confirm:{action_id}` ate ao portao.

    Chama o `confirmar` pela porta `accoes_do_dono`, com o tenant e o contacto
    **do estado** — os da invocacao — e o `id` do botao. O portao faz o resto: a
    forma, o papel, o bloqueio de vinte e quatro horas depois de uma troca, o
    mesmo contacto, a validade e o *compare-and-set* que faz o duplo toque dar
    uma confirmacao. Este no **nao decide nada** sobre a accao.

    **A resposta nao distingue o que um estranho nao deve saber.** `desconhecida`,
    `outro_contacto`, `nao_e_dono` e `nao_e_botao` dizem a mesma frase: dizer
    «esse botao e de outro contacto» era um oraculo sobre as accoes de outros.

    Sem porta ligada, nada se confirma e o dono e avisado — o lado seguro.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        if estado.get("intent") == "responder_orcamento":
            # KAM-220, aresta 36: o texto do dono com o valor de um pedido. E o
            # outro lado do mesmo botao — o eco que este ramo devolve e o botao
            # que o ramo de baixo confirma.
            return await _responder_orcamento(deps, estado)
        if estado.get("intent") in ("modulos", "catalogo"):
            # KAM-119, arestas 11 e 37: a conversa do catalogo (`catalogo.py`).
            return await catalogo.tratar(deps, estado)
        if estado.get("intent") == "social":
            # KAM-121, aresta 38: a conversa social (`social.py`).
            return await social.tratar(deps, estado)
        if estado.get("intent") == "confirmar_pagamento":
            # KAM-318, aresta 39: o valor do dono a `manual_confirmar`.
            return await _confirmar_pagamento(deps, estado)
        if estado.get("intent") == aprovacao.INTENCAO:
            return await aprovacao.tratar(deps, estado, _botao_do_turno(estado), _texto_do_cliente(estado))
        porta = deps.accoes_do_dono
        if porta is None:
            return _resposta_estatica(MSG_CONFIRMACAO_INDISPONIVEL)
        botao = _botao_do_turno(estado)
        desfecho = await porta.confirmar(estado["tenant_id"], estado["contact_id"], botao)
        if desfecho in (accoes.CONFIRMADA, accoes.JA_CONFIRMADA):
            # **A accao executa aqui** (KAM-123), e tambem num `ja_confirmada`:
            # o botao gasta-se na confirmacao, e um envio que falhou a seguir
            # (Outbound em baixo, `sem_template`) tem de poder repetir-se com o
            # mesmo botao — achado da revisao adversarial. O envio e que e
            # idempotente: tranca o pedido, so anda de `respondido`, e o
            # Outbound tem a chave `orcamento:{quote_id}:{marca}`. O duplo
            # toque continua a dar **uma** proposta, e o segundo le `ja_enviado`.
            envio = await _enviar_orcamento(deps, estado, botao)
            if envio is not None:
                return _resposta_estatica(FRASE_DO_ENVIO.get(envio, MSG_CONFIRMADA))
            # KAM-119: nao e uma proposta; se for um produto, publica-se. Tambem
            # num `ja_confirmada`, pela razao do envio: uma publicacao que o
            # Registo nao recebeu repete-se com o mesmo botao, e e idempotente.
            action_id = accoes.accao_do_botao(botao)
            if action_id is not None:
                frase = await catalogo.publicar(deps, estado, botao, action_id)
                if frase is not None:
                    return _resposta_estatica(frase)
                # KAM-122: nao e um produto; se for conteudo do social, aprova-se.
                # Tambem num `ja_confirmada`: a aprovacao e idempotente pelo `hash`.
                aprovado = await social.aprovar(deps, estado, botao, action_id)
                if aprovado is not None:
                    return aprovado
        return _resposta_estatica(FRASE_DA_CONFIRMACAO.get(desfecho, MSG_PEDIDO_NAO_ENCONTRADO))

    return no


async def _ha_pagamentos(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se este dono tem uma `confirmar_pagamento` que se possa confirmar agora."""
    porta = deps.pagamentos_manuais
    if porta is None:
        return False
    try:
        return bool(await porta.pendentes(estado["tenant_id"], estado["contact_id"]))
    except Exception:  # noqa: BLE001 — uma leitura que falha nao rebenta o turno
        return False


async def _repete_o_painel(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Um valor solto sem nada a espera dele, pouco depois de o dono responder no painel (KAM-525)."""
    porta = deps.pagamentos_manuais
    if porta is None:
        return False
    try:
        if await porta.ja_respondida_no_painel(estado["tenant_id"], estado["contact_id"], None) is None:
            return False
    except Exception:  # noqa: BLE001 — uma leitura que falha nao rebenta o turno
        return False
    # Um orcamento ou um rascunho a espera de um valor ficam com ele, como sempre.
    return not (await _ha_pendentes(deps, estado) or await catalogo.ha_resposta_a_dar(deps, estado))


async def _e_recusa(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """O «nao recebi» do dono (KAM-403), com o numero de um pedido ou com um pagamento a espera."""
    if not getattr(deps.pagamentos_manuais, "incompletos", False):
        return False
    recusa = pagamentos_incompletos.ler_recusa(texto)
    if recusa is None:
        return False
    return recusa.numero is not None or await _ha_pagamentos(deps, estado)


async def _paradas(porta: Any, estado: Mapping[str, Any]) -> bool:
    """A KAMBA parou as confirmacoes desta loja (KAM-495). Uma leitura que falha nao rebenta o turno:
    quem recusa e a base."""
    try:
        return bool(await porta.paradas(estado["tenant_id"], estado["contact_id"]))
    except Exception:  # noqa: BLE001
        return False


async def _em_espera(porta: Any, estado: Mapping[str, Any]) -> datetime | None:
    """O dono trocou de numero ha pouco (KAM-497). Uma leitura que falha nao rebenta o turno."""
    try:
        return await porta.em_espera(estado["tenant_id"], estado["contact_id"])
    except Exception:  # noqa: BLE001
        return None


async def _recusar_pagamento(
    porta: Any, estado: Mapping[str, Any], numero: str | None
) -> dict[str, Any]:
    """A cobranca que o dono diz nao ter recebido volta a por pagar. Quem decide e a base."""
    try:
        pendentes = await porta.pendentes(estado["tenant_id"], estado["contact_id"])
        alvos = [p for p in pendentes if numero is None or p.numero_publico == numero]
        if len(alvos) > 1:
            return _resposta_estatica(pagamentos_incompletos.QUAL_RECUSA)
        if alvos:
            alvo = alvos[0]
        elif numero is None:
            return _resposta_estatica(pagamentos_incompletos.RECUSA_SEM_PAGAMENTO)
        else:
            # Sem accao dele: recebeu e enganou-se, ou o cliente nunca disse que pagou.
            pedido = await porta.numerario(estado["tenant_id"], estado["contact_id"], numero)
            if pedido is None:
                return _resposta_estatica(MSG_PAGAMENTO_NAO_ENCONTRADO)
            if pedido.pendente is None:
                frase = _ja_nao_se_recebe(pedido)
                return _resposta_estatica(frase.format(numero_publico=numero))
            alvo = pedido.pendente
        recusada = await porta.recusar(
            estado["tenant_id"], estado["contact_id"], alvo.charge_id, estado["turn_id"]
        )
    except Exception:  # noqa: BLE001 — a base em baixo diz-se, e nao rebenta
        return _resposta_estatica(MSG_PAGAMENTO_INDISPONIVEL)
    modelo = pagamentos_incompletos.RECUSADO if recusada else pagamentos_incompletos.NADA_A_RECUSAR
    return _resposta_estatica(modelo.format(numero_publico=alvo.numero_publico))


async def _numerario(
    deps: Dependencias, estado: Mapping[str, Any], numero: str | None
) -> pagamento_manual.NumerarioDoPedido | None:
    """O pedido em numerario que o dono nomeou (KAM-401), ou `None`. Uma leitura que falha levanta
    no `confirm`, onde se diz ao dono; aqui so se escolhe o caminho."""
    porta = deps.pagamentos_manuais
    if porta is None or numero is None:
        return None
    try:
        return await porta.numerario(estado["tenant_id"], estado["contact_id"], numero)
    except Exception:  # noqa: BLE001 — a frase da base em baixo sai do `confirm`
        return pagamento_manual.NumerarioDoPedido(numero, None)


def _ja_nao_se_recebe(pedido: pagamento_manual.NumerarioDoPedido) -> str:
    if pedido.por_outra:
        return MSG_PAGO_POR_OUTRA
    return MSG_NUMERARIO_JA_PAGO if pedido.pago else MSG_NUMERARIO_FECHADO


async def _fala_de_numerario(
    deps: Dependencias, estado: Mapping[str, Any], texto: str
) -> pagamento_manual.NumerarioDoPedido | None:
    """O pedido em numerario de uma mensagem sobre dinheiro recebido, escrita de outra maneira.

    «Recebi 25000 do pedido X» nao confirma, mas tambem nao pode ir ao fora de ambito: o dono
    ficava a julgar que avisou, e o pedido pago fechava por prazo.
    """
    if intencao_por_regras(texto) == "humano" or not (
        re.search(r"\bpag|\breceb", _sem_acentos(texto))
        or pagamento_manual.ler_recebimento(texto) is not None
    ):
        return None
    for numero in pagamento_manual.numeros_no_texto(texto):
        achado = await _numerario(deps, estado, numero)
        if achado is not None:
            return achado
    return None


async def _confirmar_pagamento(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O valor do dono a `manual_confirmar` da accao pendente (KAM-318, criterio 4).

    **A base decide**: o valor, quem confirma, os limites e a segunda aprovacao
    sao da `manual_confirmar`, e este no so escolhe **que** accao — a unica
    pendente, ou a do numero do pedido escrito antes do valor. Com duas ou mais e
    sem numero, pede «<numero do pedido> <valor>» e nada se chama. A mensagem e
    o `turn_id` do turno, o `canal_msg_id` da idempotencia da base.
    """
    porta = deps.pagamentos_manuais
    texto = _texto_do_cliente(estado)
    lida = pagamento_manual.ler_mensagem_do_dono(texto)
    if porta is None:
        return _resposta_estatica(MSG_PAGAMENTO_INDISPONIVEL)
    # Com um valor escrito segue para a base, que recusa e deixa a tentativa no ledger.
    if lida is None and await _paradas(porta, estado):
        return _resposta_estatica(confirmacoes_paradas.PARADAS)
    # Um valor solto com outra coisa a espera de um valor pode nao ser do pagamento: pergunta-se, como sempre.
    solto = lida is not None and lida[0] is None and (
        await _ha_pendentes(deps, estado) or await catalogo.ha_resposta_a_dar(deps, estado)
    )
    if not solto and (desde := await _em_espera(porta, estado)) is not None:
        return _resposta_estatica(dono_novo.frase(desde))
    if await _e_recusa(deps, estado, texto):
        recusa = pagamentos_incompletos.ler_recusa(texto)
        return await _recusar_pagamento(porta, estado, recusa.numero if recusa else None)
    if lida is None and (falado := await _fala_de_numerario(deps, estado, texto)) is not None:
        lida = pagamento_manual.ler_recebimento(texto)
        if lida is None and falado.pendente is not None:
            return _resposta_estatica(
                MSG_NUMERARIO_COMO_CONFIRMAR.format(numero_publico=falado.numero_publico)
            )
        if lida is None:
            lida = (falado.numero_publico, 0)  # ja nao ha o que confirmar: diz-se porque
    if lida is None:
        return _resposta_estatica(await _pede_o_valor(porta, estado))
    numero, valor = lida
    if solto:
        # Achado 1 da revisao adversarial: com um orcamento ou um rascunho do
        # catalogo tambem a espera de um valor, um valor solto nao confirma
        # dinheiro. O pagamento pede o numero do pedido; o orcamento, o `ORC-…`.
        try:
            _, abertos, cortada = await _qual_pedido(deps, estado, None)
            linhas = [MSG_VALOR_DO_ORCAMENTO, *_referencias(abertos, cortada)] if abertos else []
        except Exception:  # noqa: BLE001 — sem a lista diz-se a mesma pergunta, e nada se confirma
            linhas = [MSG_VALOR_DO_ORCAMENTO_SEM_LISTA]
        return _resposta_estatica("\n".join((MSG_VALOR_DE_QUE, *linhas)))
    try:
        em_numerario = (
            None
            if numero is None
            else await porta.numerario(estado["tenant_id"], estado["contact_id"], numero)
        )
        if em_numerario is not None and em_numerario.pendente is None:
            frase = _ja_nao_se_recebe(em_numerario)
            return _resposta_estatica(frase.format(numero_publico=em_numerario.numero_publico))
        if em_numerario is not None:
            alvos = [em_numerario.pendente]
        else:
            lidos = await porta.pendentes(estado["tenant_id"], estado["contact_id"])
            alvos = [p for p in lidos if numero is None or p.numero_publico == numero]
        if len(alvos) > 1:
            return _resposta_estatica(MSG_QUAL_PAGAMENTO)
        if numero is None:
            # KAM-525: o dono respondeu no painel a outro pagamento, e a pergunta desse ainda esta na
            # conversa. O valor pode ser dele, e nao confirma o que sobra.
            respondida = await porta.ja_respondida_no_painel(
                estado["tenant_id"], estado["contact_id"], alvos[0].charge_id if alvos else None
            )
            if respondida is not None:
                return _resposta_estatica(
                    resposta_no_painel.frase(respondida, alvos[0].numero_publico if alvos else None)
                )
        if not alvos:
            return _resposta_estatica(MSG_PAGAMENTO_NAO_ENCONTRADO)
        confirmacao = await porta.confirmar(
            estado["tenant_id"], estado["contact_id"], alvos[0], estado["turn_id"], valor
        )
    except Exception:  # noqa: BLE001 — a base em baixo diz-se, e nao rebenta
        return _resposta_estatica(MSG_PAGAMENTO_INDISPONIVEL)
    return _resposta_estatica(frase_do_pagamento(confirmacao))


async def _pede_o_valor(porta: Any, estado: Mapping[str, Any]) -> str:
    """A pergunta pelo valor: em numerario nao se manda o dono a app do banco (KAM-401)."""
    try:
        lidos = await porta.pendentes(estado["tenant_id"], estado["contact_id"])
        com_numero = len(lidos) == 1 and (
            await porta.ja_respondida_no_painel(
                estado["tenant_id"], estado["contact_id"], lidos[0].charge_id
            )
            is not None
        )
    except Exception:  # noqa: BLE001 — a pergunta de sempre serve, e o valor confirma-se depois
        lidos, com_numero = [], False
    so_numerario = bool(lidos) and all(p.numerario for p in lidos)
    frase = MSG_NUMERARIO_PEDE_O_VALOR if so_numerario else MSG_PAGAMENTO_PEDE_O_VALOR
    if com_numero:
        frase = resposta_no_painel.PEDE_COM_O_NUMERO.format(numero_publico=lidos[0].numero_publico)
    if getattr(porta, "incompletos", False):
        return f"{frase}\n{pagamentos_incompletos.OU_NAO_RECEBEU}"
    return frase


def frase_do_pagamento(confirmacao: pagamento_manual.Confirmacao) -> str:
    """A decisao da base em pt-PT, com o numero do pedido e **sem** o total nem o que falta (KAM-403)."""
    do_incompleto = (
        pagamentos_incompletos.frase(confirmacao.decisao, confirmacao.motivo, confirmacao.estado, confirmacao.parte)
        if confirmacao.incompletos
        else None
    )
    if do_incompleto is not None:
        modelo = do_incompleto
    elif confirmacao.decisao == "confirma":
        modelo = MSG_PAGAMENTO_CONFIRMADO
    elif confirmacao.decisao == "exige_segunda":
        modelo = segunda_pessoa.AO_DONO.get(confirmacao.segunda or "", pagamento_manual.SEGUNDA)
    elif confirmacao.decisao == "retem":
        modelo = (
            pagamento_manual.RETIDO_EM_NUMERARIO if confirmacao.numerario else pagamento_manual.RETIDO
        )
    elif confirmacao.numerario and confirmacao.motivo == "valor_nao_bate":
        modelo = MSG_NUMERARIO_VALOR_NAO_BATE
    else:
        modelo = FRASE_DA_REJEICAO.get(confirmacao.motivo or "", MSG_PAGAMENTO_REJEITADO)
    return modelo.format(numero_publico=confirmacao.numero_publico)


async def _enviar_orcamento(deps: Dependencias, estado: Mapping[str, Any], botao: str) -> str | None:
    """O desfecho do envio de uma proposta, ou `None` se a accao nao for uma.

    Sem porta ligada **nada se envia** e fica a frase da confirmacao, que nao
    diz que a proposta saiu; uma accao de outro tipo devolve `None` tambem.
    """
    action_id = accoes.accao_do_botao(botao)
    porta = deps.orcamentos
    if action_id is None or porta is None:
        return None
    try:
        envio = await porta.enviar(estado["tenant_id"], estado["contact_id"], action_id)
    except Exception:  # noqa: BLE001 — o turno do dono nao rebenta por isto
        # A base ou o Outbound falharam a meio. O pedido so muda depois de o
        # Outbound responder (KAM-221: o registo e outra transaccao), e o mesmo
        # botao tenta outra vez com a mesma chave; a frase nao diz que a
        # proposta saiu, e serve a qualquer tipo de accao.
        return FALHA_DO_ENVIO
    if envio.desfecho == orcamento_repo.NAO_E_ORCAMENTO:
        return None
    return envio.desfecho


# ------------------------------------------------- os tres de texto de persona


def ask_repeat(deps: Dependencias):
    """Transicao 6 -> 22: a nota de voz que nao se percebeu."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        sem_texto = estado.get("input_kind") == ENTRADA_SEM_TEXTO
        return _resposta_estatica(MSG_SO_TEXTO if sem_texto else MSG_REPETIR)

    return no


def safe_reply(deps: Dependencias):
    """Transicoes 9, 14 e 21 -> 23: o texto seguro, escolhido pelo veredicto.

    O fora de ambito e **deste** grafo; os outros (cartao, abuso, pausa, saida
    bloqueada) sao da plataforma e vem da funcao partilhada, como em Servicos.

    **So saudou, e a saudacao soltou os avisos retidos: nao se responde mais nada** (KAM-380,
    decisao do fundador de 2026-12-22). Os avisos que acabaram de sair sao a resposta, e o `send`
    nao envia um texto vazio. Um pedido a serio continua a receber a oferta de uma pessoa.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        menu = estado.get("intent") == "outro" and pediu_o_menu(estado)
        texto = texto_seguro_da_guarda(estado, MSG_O_QUE_SE_FAZ_AQUI if menu else MSG_FORA_DE_AMBITO)
        if texto == MSG_FORA_DE_AMBITO and AVISOS_ENTREGUES.get() and so_saudou(estado):
            return _resposta_estatica("")
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes_seguros_da_guarda(estado, resposta["draft"]["texto"])
        if texto == MSG_O_QUE_SE_FAZ_AQUI:
            resposta["draft"]["botoes"] = (BOTAO_HUMANO,)
        return resposta

    return no


def compose(deps: Dependencias):
    """Transicao 16: os blocos. **Nenhum numero em prosa** (ADR-007).

    Tres fontes, por esta ordem: os avisos do turno, o pedido sobre o catalogo
    (que hoje so tem uma resposta honesta) e o que a `get_store_info` deixou no
    rascunho. Um aviso que este grafo nao conhece **nao levanta** — ao contrario
    do `compose` de Servicos —, porque o unico no de tool que corre aqui e o
    `tools_info` do Vendedor, e um aviso novo do dominio dele nao pode rebentar
    o turno do dono: diz-se a frase generica.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        blocos: list[dict[str, Any]] = []
        for aviso in tuple(estado.get("avisos") or ()):
            blocos.append({"type": "text", "text": FRASE_DO_AVISO.get(aviso, MSG_NAO_CONSEGUI)})
        delta: dict[str, Any] = {}
        if estado.get("intent") == "orcamento":
            # KAM-220. As ofertas vao ao estado porque o `validate` reutilizado
            # so deixa citar um `sku` que esteja nelas.
            dos_pendentes, ofertas = await _blocos_dos_pendentes(deps, estado)
            blocos.extend(dos_pendentes)
            delta["ofertas"] = tuple(ofertas)
        blocos.extend(_blocos_dos_dados(estado))
        if not blocos:
            blocos.append({"type": "text", "text": MSG_NAO_ENTENDI})
        # Preserva o rascunho em vez de o substituir — a licao do achado 9 da
        # revisao do KAM-031, que o `compose` de Servicos tambem escreve.
        delta["draft"] = dict(rascunho, blocos=tuple(blocos))
        return delta

    return no


# ------------------------------------------------------------------ os textos
#
# **Sem digitos**, todos: os do `ask_repeat` e do `safe_reply` vao direitos ao
# `send` sem passar pelo validador, e os do `compose` sao blocos `text`, que o
# *renderer* recusa com digitos.

MSG_FORA_DE_AMBITO: Final = (
    "Por aqui trato do catálogo e da informação da loja. As vendas e as encomendas estão no painel da "
    "loja, em Encomendas. Prefere falar com uma pessoa?"
)
#: KAM-632. A resposta a quem pede um menu. *Proposta*. So diz o que vale em qualquer loja, com ou sem modulos.
MSG_O_QUE_SE_FAZ_AQUI: Final = (
    "Não tenho um menu: escreva o que precisa do catálogo ou da informação da loja. Aos avisos que lhe chegarem "
    "aqui, responda aqui. As encomendas, os preços e as definições estão no painel da loja."
)
MSG_REPETIR: Final = (
    "Não consegui ouvir bem a nota de voz. Pode escrever o que precisa?"
)
MSG_NAO_ENTENDI: Final = (
    "Não percebi o que precisa. Posso dar a informação da loja e tratar do "
    "catálogo: para um produto novo, mande uma foto dele."
)
MSG_NAO_CONSEGUI: Final = "Não consegui tratar esse pedido por aqui."

#: Os pendentes do Orcamento expresso (KAM-220). Sem digitos, como os outros.
MSG_PENDENTES: Final = "Tem pedidos de orçamento em aberto:"
MSG_SEM_PENDENTES: Final = "Não tem pedidos de orçamento à espera de resposta."
MSG_PENDENTES_INDISPONIVEIS: Final = (
    "Não consigo ver os pedidos de orçamento neste momento. Tente outra vez daqui a pouco."
)
#: O eco da resposta do dono (KAM-220, criterio 3). Antes e depois da
#: pre-visualizacao, que e o texto exacto que o cliente vai ler.
MSG_ECO: Final = "O cliente vai receber esta proposta:"
MSG_ECO_BOTAO: Final = "Se estiver certa, confirme no botão para a enviar."
MSG_VALOR_POR_REESCREVER: Final = (
    "Não percebi o valor sem dúvidas. Escreva só o valor final em kwanzas, sem "
    "contas, e a referência do pedido."
)
MSG_QUAL_PEDIDO: Final = (
    "Não sei a que pedido de orçamento se refere. Escreva o valor com a referência de um destes:"
)
MSG_QUAL_PEDIDO_SEM_LISTA: Final = (
    "Não sei a que pedido de orçamento se refere. Escreva o valor com a referência ORC do pedido."
)
MSG_HA_MAIS_PEDIDOS: Final = "Há mais pedidos à espera além destes."
#: KAM-636. Um valor sem nada a espera dele. *Proposta*.
MSG_VALOR_SEM_PEDIDO: Final = (
    "Recebi um valor, mas não há nenhum pedido à espera dele. Os preços mudam-se no painel da loja."
)
MSG_VALOR_DE_UM_PAGAMENTO: Final = (
    "Se é um pagamento que recebeu, escreva o número do pedido e o valor."
)
MSG_PEDIDO_FECHADO: Final = "Esse pedido já está fechado e não se responde."
MSG_SEM_MODULO_DE_ORCAMENTO: Final = "O Orçamento expresso não está activo para a sua loja."
MSG_COMO_RESPONDER: Final = (
    "Para responder, escreva o valor final e a referência do pedido. Se quiser "
    "juntar condições, escreva-as no fim, a seguir a Condições: (por exemplo, "
    "entrega combinada consigo). O valor só segue ao cliente depois de o "
    "confirmar no botão."
)
#: KAM-230: a marca das condicoes escrita duas vezes, ou sem nada a seguir.
MSG_CONDICOES_MAL_ESCRITAS: Final = (
    "Não percebi as condições. Escreva Condições: uma só vez, no fim, com o "
    "texto a seguir, ou envie só o valor e a referência."
)
#: KAM-230: as condicoes recusadas — numeros, tamanho, a guarda, o `screen`, ou
#: o `screen` indisponivel (sem destino autorizado, o COM em baixo, sem prazo).
#: **Nao culpa o texto**, porque a tool nao distingue as recusas para o no
#: (achado 6 da revisao): diz o que o dono pode fazer nos dois casos. Nunca diz
#: porque, pela razao da recusa do `screen`: a regra nao sai.
MSG_CONDICOES_POR_REESCREVER: Final = (
    "Não consegui aceitar essas condições. Pode enviar o orçamento sem elas, só "
    "com o valor e a referência, ou reescrevê-las sem números."
)

#: As frases do `confirm` (KAM-211). Sem digitos, pela razao dos outros textos.
#: **A confirmacao regista-se; a accao em si e do modulo** (KAM-119, KAM-121,
#: KAM-123), e por isso a frase nao diz que a accao foi feita.
MSG_CONFIRMADA: Final = "Confirmação registada."
MSG_JA_CONFIRMADA: Final = "Este pedido já estava confirmado."
MSG_EXPIRADA: Final = (
    "Este botão já não vale. Peça outra vez e confirme no botão novo."
)
MSG_BLOQUEADA_PELA_TROCA: Final = (
    "Por segurança, depois de mudar o telefone as acções sensíveis ficam "
    "bloqueadas durante um dia."
)
MSG_PEDIDO_NAO_ENCONTRADO: Final = (
    "Não encontrei esse pedido. Peça outra vez e confirme no botão novo."
)
MSG_CONFIRMACAO_INDISPONIVEL: Final = (
    "Não consigo confirmar pedidos neste momento. Tente outra vez daqui a pouco."
)

#: As frases da confirmacao do pagamento manual (KAM-318). Sem digitos: o
#: `{numero_publico}` e o pedido do proprio dono, e o valor nunca se repete.
MSG_PAGAMENTO_CONFIRMADO: Final = "Pagamento do pedido {numero_publico} confirmado."
MSG_PAGAMENTO_VALOR_NAO_BATE: Final = (
    "O valor não bate com o do pedido {numero_publico}, e o pagamento não foi "
    "confirmado. Confirme na sua app do banco: o cliente tem de declarar o "
    "pagamento outra vez."
)
MSG_PAGAMENTO_SEM_CONFIRMADOR: Final = (
    "O pagamento do pedido {numero_publico} não foi confirmado: este contacto não "
    "está registado para confirmar pagamentos da loja."
)
MSG_PAGAMENTO_OUTRO_CONFIRMADOR: Final = (
    "O pagamento do pedido {numero_publico} não foi confirmado: precisa de outro "
    "confirmador da loja."
)
MSG_PAGAMENTO_REJEITADO: Final = "O pagamento do pedido {numero_publico} não foi confirmado."
MSG_QUAL_PAGAMENTO: Final = (
    "Tem mais de um pagamento a confirmar. Escreva o número do pedido e o valor, "
    "assim: <número do pedido> <valor>."
)
MSG_VALOR_DE_QUE: Final = (
    "Há um pagamento e outro pedido seu à espera de um valor. Para confirmar o "
    "pagamento, escreva o número do pedido e o valor, assim: <número do pedido> "
    "<valor>."
)
MSG_VALOR_DO_ORCAMENTO: Final = "Para um orçamento, escreva o valor com a referência dele:"
MSG_VALOR_DO_ORCAMENTO_SEM_LISTA: Final = "Para um orçamento, escreva a referência ORC e o valor."
MSG_PAGAMENTO_PEDE_O_VALOR: Final = (
    "Para confirmar o pagamento, escreva só o valor que viu na sua app do banco, "
    "em kwanzas. Uma resposta sem o valor não confirma o pagamento."
)
MSG_PAGAMENTO_NAO_ENCONTRADO: Final = (
    "Não encontrei esse pedido nos pagamentos a confirmar."
)
MSG_PAGAMENTO_INDISPONIVEL: Final = (
    "Não consigo confirmar pagamentos neste momento. Tente outra vez daqui a pouco."
)

#: KAM-401, *proposta*. O dono diz que recebeu dinheiro na mao.
MSG_NUMERARIO_PEDE_O_VALOR: Final = (
    "Para confirmar o pagamento, escreva só o valor que recebeu, em kwanzas. Uma "
    "resposta sem o valor não confirma o pagamento."
)
MSG_NUMERARIO_COMO_CONFIRMAR: Final = (
    "Ainda não confirmei o pagamento do pedido {numero_publico}. Se já recebeu o "
    "dinheiro, escreva só o número do pedido e o valor que recebeu, em kwanzas, nesta "
    "ordem e sem mais palavras."
)
MSG_NUMERARIO_VALOR_NAO_BATE: Final = (
    "O valor não bate com o do pedido {numero_publico}, e o pagamento não foi "
    "confirmado. Conte o dinheiro e escreva outra vez o número do pedido e o valor "
    "que recebeu."
)
MSG_NUMERARIO_JA_PAGO: Final = "O pedido {numero_publico} já está pago."
MSG_PAGO_POR_OUTRA: Final = (
    "O pedido {numero_publico} já está pago por outro meio. Se também recebeu "
    "este dinheiro, devolva-o ao cliente."
)
MSG_NUMERARIO_FECHADO: Final = (
    "O pedido {numero_publico} já não espera pagamento: o prazo passou, ou foi "
    "cancelado. Se o cliente ainda o quer, tem de fazer outro pedido."
)

#: O `motivo` de uma `rejeita` da `manual_confirmar` -> a frase. Os da `0032`.
FRASE_DA_REJEICAO: Final = {
    "valor_nao_bate": MSG_PAGAMENTO_VALOR_NAO_BATE,
    "sem_confirmador": MSG_PAGAMENTO_SEM_CONFIRMADOR,
    "cliente_nao_confirma": MSG_PAGAMENTO_SEM_CONFIRMADOR,
    "mesmo_confirmador": MSG_PAGAMENTO_OUTRO_CONFIRMADOR,
    "sem_segunda_aprovacao": MSG_PAGAMENTO_OUTRO_CONFIRMADOR,
    confirmacoes_paradas.MOTIVO: confirmacoes_paradas.PARADAS,
    dono_novo.MOTIVO: dono_novo.EM_ESPERA,
}

#: O desfecho do `confirmar` -> a frase. Os que um estranho nao deve distinguir
#: ficam de fora e caem no `MSG_PEDIDO_NAO_ENCONTRADO` — ver o `confirm`.
FRASE_DA_CONFIRMACAO: Final = {
    accoes.CONFIRMADA: MSG_CONFIRMADA,
    accoes.JA_CONFIRMADA: MSG_JA_CONFIRMADA,
    accoes.EXPIRADA: MSG_EXPIRADA,
    accoes.BLOQUEADA_PELA_TROCA: MSG_BLOQUEADA_PELA_TROCA,
}

#: As frases do envio de uma proposta de orcamento (KAM-123). Sem digitos, e
#: **sem o valor**: o dono ja o viu no eco, e repeti-lo aqui era um numero sem
#: *fact* no texto do dono.
MSG_PROPOSTA_ENVIADA: Final = "Proposta enviada ao cliente."
MSG_PROPOSTA_A_ESPERA: Final = (
    "O cliente não fala connosco há mais de um dia. Mandei-lhe um aviso de que o "
    "orçamento está pronto, e o valor segue quando ele responder."
)
MSG_PROPOSTA_NAO_ENVIADA: Final = (
    "Não consegui enviar a proposta agora. O pedido continua pendente; tente "
    "outra vez mais tarde."
)
MSG_PROPOSTA_JA_ENVIADA: Final = "Esta proposta já tinha sido enviada."
MSG_PROPOSTA_DESACTUALIZADA: Final = (
    "Este botão era de um valor anterior. Use o botão da última resposta."
)
MSG_CONFIRMACAO_SEM_CONCLUSAO: Final = (
    "Confirmação registada, mas não consegui concluir o pedido agora. Toque outra "
    "vez no mesmo botão daqui a pouco."
)

#: O desfecho do no quando a porta levanta. Nao e da lista do `enviar`: e do no.
FALHA_DO_ENVIO: Final = "falha_do_envio"

FRASE_DO_ENVIO: Final = {
    FALHA_DO_ENVIO: MSG_CONFIRMACAO_SEM_CONCLUSAO,
    orcamento_repo.ENVIADO: MSG_PROPOSTA_ENVIADA,
    orcamento_repo.AGUARDA_JANELA: MSG_PROPOSTA_A_ESPERA,
    orcamento_repo.NAO_ENVIADO: MSG_PROPOSTA_NAO_ENVIADA,
    orcamento_repo.JA_ENVIADO: MSG_PROPOSTA_JA_ENVIADA,
    orcamento_repo.DESACTUALIZADO: MSG_PROPOSTA_DESACTUALIZADA,
}

#: Os avisos que o `tools_info` pode deixar (o `_aviso_do_erro` do Vendedor).
FRASE_DO_AVISO: Final = {
    UPSTREAM_TIMEOUT: "O sistema demorou a responder. Tente outra vez daqui a pouco.",
    UPSTREAM_DOWN: "O sistema não responde neste momento. Tente outra vez daqui a pouco.",
    LIMIT_EXCEEDED: "Este pedido passa o limite do plano da loja.",
}


#: Os dezassete nos pelo nome. E a tabela que o `build_graph` percorre.
NOS_DO_GRAFO: Final = {
    # Reutilizados sem uma linha nova (ADR-012, §21.4).
    "ingest": ingest,
    "stt": stt,
    "guard_in": guard_in,
    "tools_info": tools_info,
    "validate": validate,
    "guard_out": guard_out,
    "send": send,
    "handoff_prepare": handoff_prepare,
    "handoff_wait": handoff_wait,
    "handoff_close": handoff_close,
    "draft_prepare": draft_prepare,
    "draft_wait": draft_wait,
    # Proprios desta persona.
    "classify": classify,
    "confirm": confirm,
    "compose": compose,
    "safe_reply": safe_reply,
    "ask_repeat": ask_repeat,
}
