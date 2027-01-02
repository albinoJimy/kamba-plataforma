"""Os encaminhadores do §7.4 — e todos sao funcoes puras do estado.

**Sao treze entradas no `POR_NO` e doze funcoes**, porque o `r_upstream` serve
dois nos. O cabecalho dizia «os dez encaminhadores … e os dez sao funcoes puras»,
o que era verdade no KAM-031 e deixou de ser com o KAM-114 (o `r_send` e o
`r_draft`); a contagem fica agora na lista do fim, que e onde se pode medir, e
nao numa frase que ninguem confronta. Apanhado pela revisao adversarial (C12).

## Puras, e porque e que isso e a propriedade que importa

Um encaminhador que pergunte algo ao mundo pergunta-o **depois** de o no ja ter
perguntado, e o §7.3 nao tem sitio para duas respostas diferentes no mesmo
turno. Pior: a fonte do ritmo (o `aceita_o_ritmo` do KAM-025) **registra a
chegada** numa janela deslizante — perguntar-lhe duas vezes gastava duas vagas
das vinte por minuto e cortava o tecto a metade, sem nada no resultado o
denunciar. Por isso o no decide e escreve, e o encaminhador le.

A consequencia pratica e que a tabela de decisao de cada um se mede com um
`dict`, sem grafo, sem base e sem tools — e e o que o criterio «teste de cada
router (tabela de decisao)» pede.

## Todos caem para o lado seguro

Cada um tem um ramo de omissao, e nenhum deles e «segue em frente»:

* um `veredicto` de guarda que nao esteja nos seis vai a `safe_reply`;
* uma `intent` que nao esteja nas nove vai a `safe_reply` (chave `other`);
* uma `intent` que o modo deterministico nao serve vai ao menu, nunca em frente, salvo se
  veio de um toque num id nosso (KAM-458);
* um `stt` ilegivel vai a `ask_repeat`;
* um `validate` sem veredicto conta como falha.

E a mesma regra do `do_humano` do `turno.py`: lista de permitidos e nao de
proibidos, porque um valor novo no dominio fecha a porta por omissao.
"""

from __future__ import annotations

from typing import Any, Final

from ...concierge.maquina import DECISOES_QUE_ENVIAM
from ...estado import ENTRADA_SEM_TEXTO
from ...saida import (
    PREFIXO_DA_CORRECCAO,
    PREFIXO_DA_FALTA,
    PREFIXO_DO_NOVO_DIA,
    PREFIXO_DO_RECEBEU,
    PREFIXO_DE_DESISTIR,
    PREFIXO_DA_FORMA,
    PREFIXO_DA_ZONA,
    PREFIXO_DE_MAIS,
    PREFIXO_DE_OUTRO_MEIO,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DE_TENTAR,
    PREFIXO_DO_COMPROVATIVO,
    PREFIXO_DO_BAIRRO,
    PREFIXO_DO_MEIO,
    PREFIXO_DO_MODO,
    PREFIXO_DO_RESTO,
)
from ...tls.erros import UPSTREAM_DOWN, UPSTREAM_TIMEOUT
from ...validador.render import PREFIXO_DO_CARRINHO, PREFIXO_DO_PONTO
from .apoio import _botao_do_turno, _opcao_do_turno
from .arestas import (
    AVISOS_DOS_DADOS,
    INTENCOES,
    MEIO_POR_ESCOLHER,
    STALE_CONFIRMATION,
    VEREDICTOS_DE_GUARDA,
)
from .assuntos import COM_TEXTO, decidido
from .cancelamento import diz_qual_cancelar
from .cancelar_encomenda import larga_a_lista
from .entrega import ja_respondeu
from .ficha import quer_outro_produto
from .degradado import intencoes
from .leitura import _texto_do_turno, nao_quer_cancelar, pediu_cancelamento
from .textos import BOTAO_CANCELAR

#: Os codigos que mandam o turno ao *handoff* pelas arestas 22 e 26.
CODIGOS_DE_UPSTREAM: Final = (UPSTREAM_TIMEOUT, UPSTREAM_DOWN)

#: A chave do `path_map` de `classify` para cada uma das nove intencoes
#: (§7.3 linhas 11 a 17).
CHAVE_DA_INTENCAO: Final = {
    "produto": "search",
    "preco_stock": "search",
    "comprar": "buy",
    "confirmar": "confirm",
    "pagamento_estado": "status",
    "encomenda": "status",
    "info_loja": "info",
    "humano": "human",
    "outro": "other",
}

#: A chave do `path_map` de `guard_in` para cada veredicto (§7.3 linhas 8 a 10).
CHAVE_DO_VEREDICTO: Final = {
    "ok": "ok",
    "injection": "safe",
    "abuse": "safe",
    "out_of_domain": "safe",
    "card_data": "safe",
    "sensitive": "human",
}

#: O tecto de repeticoes de citacao (§7.3 linha 30; dicionario §3.31).
TECTO_DE_CITACAO: Final = 1

#: Os niveis de confianca do STT. **Proposta**, e o §10 di-lo por extenso —
#: «limiares iniciais herdados do Whisper de referencia (INDICIO), a calibrar com
#: audio PT-AO». Quem os calibra e o KAM-036; aqui estao para que o ramo exista e
#: se possa medir, e nao para fingir que estao decididos.
CONFIANCA_ALTA: Final = 0.7
CONFIANCA_MEDIA: Final = 0.4

#: A lingua que o §10 aceita sem *handoff*.
IDIOMA_SUPORTADO: Final = "pt"


def r_ingest(estado: dict[str, Any]) -> str:
    """Linhas 2, 3 e 4: audio, texto/botao, ou fim silencioso.

    O que nao traz texto toma a linha do audio, e acaba no `ask_repeat` (`ENTRADA_SEM_TEXTO`).
    """
    if estado.get("admissao") is not None:
        return "end"
    return "stt" if estado.get("input_kind") in ("audio", ENTRADA_SEM_TEXTO) else "guard_in"


def r_stt(estado: dict[str, Any]) -> str:
    """Linhas 5, 6 e 7 — e a omissao e `repeat`, nao `ok`.

    O §14 escreve «STT indisponivel -> `ask_repeat` pedindo texto», e um `stt`
    ausente ou ilegivel e isso: nao se segue para o `guard_in` com um texto que
    ninguem transcreveu.
    """
    stt = estado.get("stt")
    if not isinstance(stt, dict):
        return "repeat"
    if stt.get("idioma") not in (None, IDIOMA_SUPORTADO):
        return "human"
    if stt.get("excedeu_duracao"):
        return "human"
    confianca = stt.get("confianca")
    if not isinstance(confianca, (int, float)):
        return "repeat"
    if confianca >= CONFIANCA_ALTA:
        return "ok"
    if confianca >= CONFIANCA_MEDIA:
        return "repeat"
    return "human"


def r_guard(estado: dict[str, Any]) -> str:
    """Linhas 8, 9 e 10, pelo veredicto da guarda de entrada."""
    guarda = estado.get("guard")
    veredicto = guarda.get("veredicto") if isinstance(guarda, dict) else None
    if veredicto not in VEREDICTOS_DE_GUARDA:
        # Um veredicto fora dos seis **nao** segue para o `classify`: e a regra
        # do `fail-closed` do §8.4, e o unico caminho que nao arrisca nada e o
        # texto estatico.
        return "safe"
    if veredicto == "injection" and guarda.get("escalada") == "handoff":
        # KAM-033, criterio 5: a terceira injeccao na hora vai a *handoff* pela
        # **mesma** aresta do `sensitive` (linha 10), e nao por uma nova — o
        # grafo continua com as quarenta e duas arestas do §7.3.
        return "human"
    return CHAVE_DO_VEREDICTO[veredicto]


def r_intent(estado: dict[str, Any]) -> str:
    """Linhas 11 a 17 pelas nove intencoes, e a 44 em modo degradado (KAM-037).

    **A degradacao decide-se antes da intencao, e nao em vez dela.** Um turno
    degradado continua a ter intencao — e por ela que se sabe se ha no de
    trabalho — e o que muda e o destino de quem **nao** tem: em modo normal uma
    intencao de catalogo **escrita** vai ao `retrieve`, e em modo degradado vai ao
    `degraded_menu`. A que veio de um toque segue como em modo normal (KAM-458).

    As cinco intencoes que o modo serve (`intencoes.SERVIDAS`) tomam as linhas
    13 a 16 do §7.3 como qualquer outro turno — o `confirm_gate`, o
    `order_status`, o `tools_info` e o `handoff_prepare` nao sabem que estao a
    correr degradados, e nao precisam de saber. E o que «reutiliza o grafo
    normal» quer dizer na pratica.

    **A omissao continua a ser `other` e nao `menu`**, e a assimetria tem razao:
    um `intent` fora das nove e um estado que ninguem escreveu de proposito, e o
    `safe_reply` e o unico caminho que nao arrisca nada. Degradado ou nao, um
    valor desconhecido nao escolhe o caminho novo.
    """
    intencao = estado.get("intent")
    if intencao not in INTENCOES:
        return "other"
    if intencao == "encomenda" and "pagar" in (estado.get("escolha_do_turno") or {}):
        return "pay"  # KAM-681: «manda o IBAN», com o pedido ja sabido. Vale tambem no modo degradado.
    if intencao == "encomenda" and _botao_do_turno(estado).startswith(
        (
            PREFIXO_DE_RETOMAR,
            PREFIXO_DA_FORMA,
            PREFIXO_DO_MEIO,
            PREFIXO_DA_FALTA,
            PREFIXO_DA_CORRECCAO,
            PREFIXO_DO_NOVO_DIA,
            PREFIXO_DO_RECEBEU,
            PREFIXO_DE_TENTAR,
            PREFIXO_DO_RESTO,
            PREFIXO_DE_OUTRO_MEIO,
            PREFIXO_DE_DESISTIR,
            PREFIXO_DO_COMPROVATIVO,
        )
    ):
        # KAM-409: o toque diz a accao; a intencao continua a ser a do pedido. Desde o KAM-400,
        # mudar o meio de um pedido ja registado e do mesmo no; e, desde o KAM-406, escolher o que
        # fazer com um artigo em falta. KAM-399: e cancelar a encomenda. O do KAM-407
        # mostra o comprovativo, que tambem sai ja escrito. KAM-408: e o novo dia de uma
        # entrega que falhou. KAM-675: e o «Sim, recebi». KAM-411: e responder a mudanca que a loja propos.
        return "pay"
    if (
        estado.get("degradado")
        and not intencoes.serve(intencao)
        and not _tocou_numa_opcao(estado, intencao)
    ):
        return "menu"
    return CHAVE_DA_INTENCAO[intencao]


def _fala_de_cancelar(estado: dict[str, Any]) -> bool:
    texto = _texto_do_turno(estado)
    return (
        pediu_cancelamento(texto)
        or nao_quer_cancelar(texto)
        or diz_qual_cancelar(estado)
        or larga_a_lista(estado)
    )


def _tocou_numa_opcao(estado: dict[str, Any], intencao: str) -> bool:
    """Se a intencao veio de um id nosso, que nao precisa de modelo (KAM-458).

    Um produto, uma quantidade, o «ver mais» as opcoes do carrinho (KAM-392) e o ponto de levantamento (KAM-397) dizem no id o
    que o cliente escolheu. O `classify` ja validou a forma e as flags de cada um: um id que
    nao e nosso, ou que a flag nao serve, chega aqui como `outro` e vai ao menu. O
    «Cancelar» tambem chega como `outro`, com o carrinho ja largado: segue para o
    `safe_reply`, que o diz, porque o menu respondia «nao consegui tratar esse pedido».
    """
    if (
        _botao_do_turno(estado) == BOTAO_CANCELAR
        # KAM-460: escrito, tambem ja largou o carrinho, e a encomenda que continua tem de se dizer.
        or (intencao == "outro" and _fala_de_cancelar(estado))
        # KAM-583: uma despedida ou uma devolucao tem resposta propria, e o menu nao a dava.
        or (intencao == "outro" and decidido(estado) in COM_TEXTO)
        or (estado.get("escolha_do_turno") or {}).get("repetir")
        # KAM-388 e KAM-384: «Outro produto» e «Procurar produto» so perguntam o que se procura.
        or quer_outro_produto(estado)
        # KAM-394: apagar os dados do cliente nao precisa de modelo.
        or estado.get("apagar_dados")
        or ja_respondeu(estado)
    ):
        # As opcoes a mostrar outra vez (KAM-458) tambem nao precisam de modelo.
        return True
    return intencao in intencoes.DE_CATALOGO and (
        _opcao_do_turno(estado) is not None
        or _botao_do_turno(estado).startswith(
            (
                PREFIXO_DO_CARRINHO,
                PREFIXO_DO_PONTO,
                PREFIXO_DE_MAIS,
                PREFIXO_DO_MODO,
                PREFIXO_DA_ZONA,
                PREFIXO_DO_BAIRRO,
            )
        )
    )


def r_hits(estado: dict[str, Any]) -> str:
    """Linhas 18 e 19: ha oferta acima do limiar, ou nao ha.

    **Le as `ofertas` e nao um `score`**, porque e o `retrieve` que compara com o
    limiar — e ele que tem o parametro. Uma oferta na lista significa «passou o
    limiar»; a lista vazia significa «nenhuma passou», que e o mesmo caminho de
    «a pesquisa nao devolveu nada».
    """
    return "hit" if estado.get("ofertas") else "miss"


def r_upstream(estado: dict[str, Any]) -> str:
    """Linhas 22 e 26, partilhado pelo `cart_build` e pelo `create_order`.

    E **um** encaminhador para os dois nos, como o §7.4 escreve: a condicao e a
    mesma (`UPSTREAM_*` apos retry) e duplica-la era deixar os dois divergirem.
    """
    avisos = estado.get("avisos") or ()
    return "down" if any(a in CODIGOS_DE_UPSTREAM for a in avisos) else "ok"


def r_confirm(estado: dict[str, Any]) -> str:
    """Linhas 23 e 24, pelo aviso que o `confirm_gate` escreveu.

    **Le o aviso e nao repete as tres perguntas do criterio 4.** Repeti-las aqui
    era avaliar o carrinho duas vezes contra um relogio que andou entre as duas,
    e com um `expira_at` a passar no meio das duas o grafo criava uma encomenda
    que o no tinha recusado.
    """
    avisos = estado.get("avisos") or ()
    if any(a in avisos for a in (STALE_CONFIRMATION, MEIO_POR_ESCOLHER, *AVISOS_DOS_DADOS)):
        # KAM-400 e KAM-394: com o meio por escolher, ou um dado do cliente por dizer, tambem nao
        # se cria nada, e o `compose` pergunta.
        return "stale"
    # KAM-220. O `confirm_gate` marcou o orcamento oferecido como tocado: o
    # botao era o `confirm:{oferta}` dele, e nao o do carrinho.
    oferecido = estado.get("orcamento_oferecido")
    if isinstance(oferecido, dict) and oferecido.get("tocado_em") == estado.get("turn_id"):
        return "orcamento"
    return "go"


def r_cite(estado: dict[str, Any]) -> str:
    """Linhas 29, 30 e 31: ok, repetir uma vez, ou *handoff*.

    O `citation_retries` que se le **ja foi incrementado** pelo `validate`: na
    primeira falha vale 1, `1 <= 1` e verdade e repete-se; na segunda vale 2 e
    vai a *handoff*. O §7.3 escreve as condicoes em funcao do valor **antes** do
    incremento («falha e `citation_retries < 1`») e as duas leituras dao o mesmo
    ramo — esta e a que nao obriga o no a guardar o valor antigo.
    """
    rascunho = estado.get("draft")
    if isinstance(rascunho, dict) and rascunho.get("ok"):
        return "ok"
    repeticoes = estado.get("citation_retries") or 0
    return "retry" if repeticoes <= TECTO_DE_CITACAO else "human"


def r_out(estado: dict[str, Any]) -> str:
    """Linhas 32 e 33, pela guarda de saida escrita no rascunho."""
    rascunho = estado.get("draft")
    if not isinstance(rascunho, dict):
        return "safe"
    return "safe" if rascunho.get("violacao") else "ok"


def r_handoff(estado: dict[str, Any]) -> str:
    """Linhas 36 e 37: espera por humano, ou mensagem de degradacao.

    O estado `degraded` e o do §11 (`HandoffUnavailable`), e a omissao e
    `degraded` e nao `wait`: sem `handoff` no estado nao ha `handoff_id` para o
    `interrupt` citar, e um `interrupt` sem referencia e uma conversa que fica
    presa a espera de uma retoma que ninguem pode mandar.
    """
    handoff = estado.get("handoff")
    if not isinstance(handoff, dict):
        return "degraded"
    return "wait" if handoff.get("status") == "waiting" else "degraded"


def r_send(estado: dict[str, Any]) -> str:
    """Linhas 35 e 40: enviado, ou a caminho da aprovacao humana (KAM-114).

    **A omissao e `enviado` e nao `aprovar`**, e isso e deliberado: sem
    `concierge` no estado — que e o caso de todos os *tenants* fora do Piloto —
    o turno acaba como o KAM-031 o entregou. Encaminhar por omissao para a
    aprovacao punha **toda** a plataforma a espera de um operador que nao
    existe.

    A barreira do criterio 1 nao esta aqui: esta no `send`, que e quem decide
    nao enfileirar. Este encaminhador le o que ele decidiu — `a_aprovar` — e nao
    repete a leitura da politica, que e I/O e ja foi feita uma vez neste turno.
    """
    concierge = estado.get("concierge")
    if not isinstance(concierge, dict):
        return "enviado"
    return "aprovar" if concierge.get("estado") == "a_aprovar" else "enviado"


def r_draft(estado: dict[str, Any]) -> str:
    """Linhas 42 e 43: a decisao manda enviar, ou acaba o turno (KAM-114).

    **A omissao e `end`**, ao contrario do `r_send`, e e a direccao segura: uma
    retoma com um corpo que esta classe nao entende **nao** faz sair uma
    mensagem. E a barreira do criterio 1 outra vez, e aqui ela e a omissao.
    """
    concierge = estado.get("concierge")
    if not isinstance(concierge, dict):
        return "end"
    return "enviar" if concierge.get("decisao") in DECISOES_QUE_ENVIAM else "end"


#: Os encaminhadores pelo no que os usa. E o que o `grafo.py` percorre, e e
#: tambem o que torna «um no condicional sem encaminhador» impossivel de
#: escrever: o `build_graph` levanta se a tabela de arestas tiver um no
#: condicional que nao esteja aqui.
POR_NO: Final = {
    "ingest": r_ingest,
    "stt": r_stt,
    "guard_in": r_guard,
    "classify": r_intent,
    "retrieve": r_hits,
    "cart_build": r_upstream,
    "confirm_gate": r_confirm,
    "create_order": r_upstream,
    "validate": r_cite,
    "guard_out": r_out,
    "handoff_prepare": r_handoff,
    # KAM-114.
    "send": r_send,
    "draft_wait": r_draft,
}
