"""O que a mensagem do cliente quer dizer, por regras e sem modelo.

As regras do `classify` ficam juntas porque a ordem delas **e** a decisao: parti-las
por etapa escondia a prioridade de umas sobre as outras.

## De onde vem o texto do cliente, e o que isso deixa em divida

O contrato `agent_invocation` (§3.13) nao leva o corpo da mensagem: o AGR
recebe identificadores. O grafo le o texto da janela `messages` do estado, que e
o que o §12 manda guardar, e **quem a enche e quem invoca o grafo**. Desde o
KAM-186 o processo invoca-o (`kamba_agr/grafos.py`). A janela chegava vazia ate
a decisao 1 do fundador de 2026-11-19 (bloco do KAM-217): o texto fica numa
fonte persistida (`platform.agent_messages`), a invocacao leva o `message_id`, e
o executor poe o texto na janela pela via unica, redigido, antes do `ainvoke`.
Grava-o o painel desde o KAM-223 e o CHR, para uma mensagem `text` do WhatsApp,
desde o KAM-232. Um turno sem `message_id` (uma foto, um audio, um toque) chega
sem texto.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from ...escolhas import frase_limpa
from .apoio import _mensagens_deste_turno, _ultima_resposta, numero_do_pedido
from .pagamento import declarou_pagamento
from .quantidade import PALAVRAS_DE_QUANTIDADE, comeca_por_quantidade, ler_quantidade


def _texto_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto do cliente **deste** turno: vazio num turno de botao.

    KAM-341 (defeito 2, CONFIRMADO no *checkpoint* de staging): num toque a
    janela nao traz mensagem nova (so uma `text` traz `message_id`, KAM-232), e
    o `_texto_do_cliente` devolvia a ultima frase guardada — a de ontem. As
    regras davam `comprar` e o `cart_build` mostrava um carrinho antigo. O
    Dono ja estava protegido (o `_botao_do_turno` dele, achado 2 do KAM-211).
    """
    if estado.get("input_kind") == "interactive":
        return ""
    return _texto_a_tratar(estado)


#: O que, depois de um «cancelar» no mesmo lote, e um pedido novo. Sem o `encomenda` nem
#: o `pagamento_estado`: «cancela» e «a minha encomenda» sao um cancelamento em duas partes.
#: Um «ja paguei» e um numero de pedido contam (`_fala_de_um_pedido`).
_RECOMECA: Final = ("humano", "info_loja", "comprar", "preco_stock", "produto")


def _fala_de_um_pedido(texto: str) -> bool:
    """Se a mensagem declara um pagamento ou traz o numero de um pedido."""
    return declarou_pagamento(texto) or numero_do_pedido(texto) is not None


def _separar_o_pedido_da_compra(textos: list[str]) -> tuple[bool, list[str]]:
    """Num lote com um pagamento (ou um pedido por consultar) e uma compra, o primeiro.

    Um turno trata um assunto, e o dinheiro ja pago vem primeiro. A compra nao se perde
    calada: o `order_status` diz para a repetir (`COMPRA_POR_REPETIR`).
    """
    if len(textos) < 2:
        return False, textos
    pedidos = [t for t in textos if _fala_de_um_pedido(t)]
    resto = "\n".join(t for t in textos if not _fala_de_um_pedido(t))
    if pedidos and (intencao_por_regras(resto) == "comprar" or compra_pela_quantidade(resto)):
        return True, pedidos
    return False, textos


def _separar_o_cancelamento(estado: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Se o lote largou o carrinho **e pediu outra coisa a seguir**, e o que ficou por tratar.

    «cancela» e «quero 2 da azul», no mesmo lote: responder so ao «cancela» deixava a compra
    sem resposta (I1), e tratar so a compra deixava o carrinho antigo. Vale o ultimo
    cancelamento, e um pedido so conta se vier **depois** dele.
    """
    textos = _mensagens_deste_turno(estado)
    for i in range(len(textos) - 1, -1, -1):
        if pediu_cancelamento(textos[i]):
            resto = textos[i + 1 :]
            junto = "\n".join(resto)
            if resto and (
                intencao_por_regras(junto) in _RECOMECA
                or compra_pela_quantidade(junto)
                or any(_fala_de_um_pedido(t) for t in resto)
            ):
                return True, resto
            break
    return False, textos


def _texto_a_tratar(estado: Mapping[str, Any]) -> str:
    """O que o turno tem para tratar, uma mensagem por linha (KAM-426).

    Num toque nao ha mensagem nova, e e a ultima frase guardada, como o
    `_texto_do_cliente`: quem nao a quer pergunta ao `_texto_do_turno`.
    """
    return "\n".join(_separar_o_pedido_da_compra(_separar_o_cancelamento(estado)[1])[1])


#: As frases que **oferecem** um colega, e que por isso levam o botao
#: `falar_com_humano` (KAM-341, defeito 1; §9.2 e C8). «Passar a conversa a um
#: colega» nao casa de proposito: e o anuncio de uma passagem, nao uma oferta.
_OFERECE_COLEGA: Final = re.compile(
    r"(?:falar com|passar a) um colega|colega pode ajudar", re.IGNORECASE
)


def oferece_um_colega(texto: str) -> bool:
    """Se o texto oferece ao cliente um colega da loja."""
    return bool(_OFERECE_COLEGA.search(texto))


#: O «sim» a oferta de um colega. **So a mensagem inteira**, e so depois de uma
#: resposta nossa que o ofereceu **numa pergunta**: e isso que nao reabre o
#: achado 13 — «quero comprar uma camisa para o meu colega» nao e uma resposta
#: curta a uma oferta —, e que impede um «ok» ao `MSG_NAO_ENTENDI`, que nao
#: pergunta nada, de abrir uma passagem (achado 3 da revisao do KAM-341).
_SIM_A_OFERTA: Final = re.compile(
    r"^\W*(?:sim|pode ser|claro|ok|quero|(?:um |o )?colega|(?:sim,? )?prefiro(?: sim)?|sim,? (?:por favor|quero|pode ser|(?:um |o )?colega))\W*$"
)
_NAO_A_OFERTA: Final = re.compile(r"^(?:nao|agora nao|nao e preciso|nao precisa|nao prefiro)(?: (?:obrigad[oa]|por favor|agora|preciso))*$")
_CORTESIA: Final = re.compile(r"^\W*(?:por favor|pfv|se faz favor|(?:muito )?obrigad[oa])?\W*$")


def aceitou_o_colega(estado: Mapping[str, Any], texto: str) -> bool:
    """Se o cliente respondeu «sim» (ou «colega») a uma oferta nossa de colega."""
    from ...validador.normalizacao import sem_acento

    oferta = _ultima_resposta(estado).rstrip()
    return (
        # Por mensagem (KAM-426): «sim» e «por favor» chegam no mesmo lote. O resto tem de
        # ser cortesia: «sim» e «quero comprar 2 camisas» e uma compra.
        any(_SIM_A_OFERTA.search(sem_acento(linha.lower())) for linha in texto.split("\n"))
        and all(
            _SIM_A_OFERTA.search(sem_acento(linha.lower()))
            or e_saudacao(linha)
            or _CORTESIA.match(sem_acento(linha.lower()))
            for linha in texto.split("\n")
        )
        and oferece_um_colega(oferta)
        and oferta.endswith("?")
    )


def recusou_o_colega(estado: Mapping[str, Any], texto: str) -> bool:
    """KAM-672. O «não» a pergunta pelo colega, quando ela saiu por nao se perceber: o cliente quer continuar por aqui."""
    from .textos import MSG_FORA_DE_AMBITO, TEXTOS_DA_ENTRADA, TEXTOS_DAS_ESCOLHAS

    perguntam = (
        MSG_FORA_DE_AMBITO, TEXTOS_DA_ENTRADA["continuo_sem_perceber"], TEXTOS_DA_ENTRADA["sou_automatico_a_meio"],
        TEXTOS_DAS_ESCOLHAS["um_colega"],
    )  # fmt: skip
    return _ultima_resposta(estado).endswith(perguntam) and _NAO_A_OFERTA.match(frase_limpa(texto)) is not None


#: As regras do `classify`, **pela ordem em que correm**, e a ordem e a decisao:
#: «quero falar com uma pessoa sobre o preco» e um pedido de humano e nao uma
#: pergunta de preco. O §15.1 manda as regras primeiro e o modelo so se elas nao
#: decidirem, e e por isso que a lista e curta — cada padrao que entra aqui e um
#: caso que o modelo deixa de ver, e tambem um caso que ninguem reve.
#: O que se conta e nao se compra: «manda 2 fotos», «preciso de 5 minutos».
_NAO_SE_VENDE: Final = (
    r"fotos?|fotografias?|imagens?|imagem|videos?|minutos?|min|horas?|dias?|semanas?|meses|"
    r"pessoas?|clientes?|perguntas?|duvidas?|vezes|desculpas?|informac\w+|coisas?|questoes"
)

#: KAM-426. Um verbo de pedir e um numero: «quero 200», «queria duas», «manda 3 dúzias». O
#: «um»/«uma» so com o «quero», como ate aqui: «preciso de uma ajuda» nao e uma compra.
_PEDE_UNIDADES: Final = (
    r"\b(?:quero|queria|queremos|preciso de|precisamos de|manda|mande|da-me)\s+"
    r"(?:(?:mais|so|apenas|umas|uns)\s+)*"
    rf"(?:\d+x?|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'um', 'uma', 'e'}))})\b"
    # Nem o que se conta e nao se compra, nem o que ja se pagou: «quero 2 camisas, ja paguei».
    rf"(?!\s+(?:{_NAO_SE_VENDE})\b)(?![\s\S]*\b(?:paguei|transferi)\b)"
)
#: O que se pede a uma loja e nao se compra: «quero pedir a factura», «queria pedir 2 orçamentos».
_NAO_SE_COMPRA: Final = (
    rf"{_NAO_SE_VENDE}|fact?uras?|recibos?|comprovativos?|orcamentos?|descontos?|reembolsos?|devoluc\w+|"
    r"trocas?|ajudas?|apoio|favor|informac\w+|opini\w+|contactos?|numeros?|horarios?|catalogos?|precos?|"
    r"localizac\w+|moradas?|dinheiro|estado|cancelamentos?|entregas?|contas?|pedidos?|encomendas?"
)
#: KAM-471. A resposta escrita ao nosso «Quer pedir?»: «pedir», «quero pedir esse», «sim, quero pedir 2»,
#: «quero pedir a camisa azul». **So no principio da mensagem**: «acabei de pedir 2» e «quanto
#: custa pedir 2?» falam de outra coisa.
_QUER_PEDIR: Final = (
    r"(?m:^)\W*(?:sim\W+)?(?:eu )?(?:(?:quero|queria|queremos) )?pedir"
    r"(?:(?: (?:este|esta|esse|essa|isso))?\W*(?m:$)"
    rf"| (?:(?:mais|so|apenas|umas|uns) )*(?:\d+x?|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'e'}))}|os?|as?)\b"
    rf"(?!\s*%)(?!\s+por cento)(?!\s+(?:\w+ )?(?:{_NAO_SE_COMPRA})\b)(?![\s\S]*\b(?:paguei|transferi)\b)\s*\w*)"
)
#: KAM-640. Quem fala do que ainda tem para pagar. «quanto falta para chegar?» e «vou pagar com
#: multicaixa» falam de outra coisa.
#: O que pode vir depois de «quanto devo» sem falar de outra coisa: «quanto tenho de pagar pela camisa?» pergunta um preco.
_E_MAIS_NADA: Final = (
    r"(?:\W+(?:pagar|ja|agora|ainda|ao todo|no total|tudo|a loja|a voces|"
    r"(?:pel|d|n)[oa] (?:meu |minha )?(?:pedido|encomenda|compra)|por favor|pfv|obrigad[oa]))*\W*(?m:$)"
)
_QUANTO_DEVO: Final = rf"\bquanto (?:e que )?(?:(?:eu|ainda|vos|lhes?) )*(?:devo|tenho (?:de|que|a|por|para) pagar){_E_MAIS_NADA}"
_POR_PAGAR: Final = (
    r"\bquanto (?:e que )?(?:(?:eu|ainda|me|nos) )*(?:falta|resta)(?: (?:por|para|de|a|eu))* ?(?:pagar|liquidar|transferir|depositar)\b"
    r"|(?m:^)\W*(?:e )?(?:quanto|o que) (?:e que )?(?:ainda )?(?:me )?falta\W*(?m:$)"
    r"|\b(?:falta quanto|ainda falta|falta (?:algum|alguma|mais)(?: \w+)?)(?: (?:por|para|eu))* (?:pagar|liquidar)\b"
    rf"|{_QUANTO_DEVO}"
    r"|\b(?:valor|dinheiro|montante) (?:em falta|que falta|por pagar)\b|\bquanto (?:e que )?(?:eu )?ja paguei\b"
)
_VOU_PAGAR: Final = (
    r"(?m:^)\W*(?:(?:ok|sim|esta bem|entao|eu|ja)\W+)*"
    r"(?:(?:vou|vamos|irei) (?:ja )?(?:pagar|transferir|depositar|fazer (?:o|a) (?:pagamento|transferencia))"
    r"|(?:pago|transfiro|deposito)(?= (?:logo|ja|agora|hoje|amanha|depois|mais tarde|daqui a pouco)))"
    r"(?:\W+(?:logo|ja|agora|hoje|amanha|depois|mais tarde|daqui a pouco|a noite|a tarde|de manha|obrigad[oa]|por favor))*\W*(?m:$)"
)
_REGRAS_DE_INTENCAO: Final = (
    # **O `humano` exige que a pessoa seja o objecto do pedido**, e nao uma
    # mencao. A revisao adversarial mediu o custo da versao larga (achado 13):
    # «quero comprar uma camisa azul **para o meu colega**» saia como `humano` e
    # ia a *handoff* — e `colega` e uma palavra das nossas proprias mensagens
    # estaticas.
    # KAM-341 (defeito 4): «quero falar com dono» caia em `produto`. O dono e a
    # loja entram **so como objecto do «falar com»**, pela mesma regra do
    # achado 13: «para o meu colega» e «da loja» continuam a nao ser `humano`.
    ("humano", r"\b(?:falar com (?:uma |um |o |a )?(?:pessoa|humano|atendente|alguem|colega|gente|dono|dona|loja)|atendente|operador|funcionari\w*)\b"
     # KAM-672: o texto do «isto é um robô?» fala em preferir uma pessoa. So a mensagem inteira.
     r"|^\W*(?:(?:nao|sim|mas|entao|eu|ok|por favor)\W+)*(?:prefiro|preferia|quero|queria) (?:um |uma )?(?:pessoa|humano|gente|colega)"
     r"(?: (?:de verdade|verdadeira|real|da loja|por favor))*\W*$"),
    ("info_loja", r"\b(?:horario|aberto|fecha\w*|morada|endereco|onde (?:fica|estao|e))\b"
    # KAM-681. «tão abertos agora?», «já abriram?». Uma caixa que veio aberta nao e a loja.
    r"|\b(?:estao|tao|loja(?: esta| ta)?) abert[oa]s?\b|^\W*(?:(?:ja|ainda) )?(?:esta|ta) abert[oa]\b|\b(?:ja abriram|ja abriu a loja)\b"
    # «Onde ficam os cabos?» e de um artigo, e nao da loja.
    r"|\bonde (?:e que )?(?:voces )?ficam(?: voces| as lojas)?\W*$|\b(?:voces )?ficam onde\W*$"),
    # **O `comprar` vem antes do `encomenda` e do `pagamento_estado`**, e exige
    # um verbo de compra ou um determinante depois do «quero»: um `quero` nu
    # apanhava «quero saber da minha encomenda». E o `entrega` solto saiu do
    # `encomenda` — «quero comprar duas camisas, a entrega e em casa?» e uma
    # compra, nao uma pergunta sobre uma encomenda.
    ("comprar", r"\b(?:comprar|compro|levar|levo|encomendar|adiciona\w*|quero (?:um|uma))\b|" + _PEDE_UNIDADES + "|" + _QUER_PEDIR),
    # KAM-640. Antes do preco: «quanto falta pagar?» ia a pesquisa do catalogo.
    ("pagamento_estado", f"{_POR_PAGAR}|{_VOU_PAGAR}"),
    ("preco_stock", r"\b(?:preco|precos|custa|quanto|stock|unidades|disponivel)\b"),
    # KAM-409: tambem no plural e sem determinante («os meus pedidos», «estado da encomenda»). Um
    # «encomendas» solto continua de fora: «fazem encomendas?» nao pergunta por nenhuma.
    ("encomenda", r"\b(?:(?:meu|minha|o|a) (?:pedido|encomenda)|(?:meus|minhas) (?:pedidos|encomendas)|"
     r"(?:estado|consultar|acompanhar|ver) (?:d?(?:[oae]s?) )?(?:pedidos?|encomendas?)|"
     r"(?:pedidos?|encomendas?) (?:pendentes?|por pagar|por concluir|em aberto|em curso)|encomendas?\b.{0,12}\b(?:ja|sai|chegou)|pedido [A-Za-z0-9-]+)\b"),
    # KAM-318: o «transferi» e o «depositei» sao declaracoes de pagamento, e vao
    # ao `order_status` como o «paguei».
    ("pagamento_estado", r"\b(?:pagamento|paguei|pago|referencia|transferenc\w*|transferi|depositei)\b"),
    ("produto", r"\b(?:tem|teem|vendem|procuro|ha|quero)\b"),
)
_INTENCAO_COMPILADA: Final = tuple(
    (nome, re.compile(padrao, re.IGNORECASE)) for nome, padrao in _REGRAS_DE_INTENCAO
)

#: O cancelamento **escrito**, que o botao nao cobre.
#:
#: A revisao adversarial mediu o que faltava (achado 3): o `_botao_do_turno` so
#: devolve algo quando `input_kind == "interactive"`, pelo que um cliente que
#: **escreva** `cancelar` — a palavra exacta que esta no botao — caia em `outro`,
#: recebia o texto de fora de ambito, e o carrinho e o `stage` ficavam
#: intactos. O botao `confirm:{cart_id}` da mensagem anterior continua no ecra
#: do WhatsApp e continuava a valer ate ao TTL. Tres turnos medidos: uma
#: encomenda criada **depois** de o cliente ter cancelado.
#: KAM-460: as formas de **pedir**, e nao as de contar («cancelaram o jogo», «cancelei a viagem»).
_FORMAS_DE_CANCELAR: Final = (
    r"(?:cancel(?:a|as|ar|arem|e|es|em|o|amento)|anul(?:a|as|ar|arem|e|es|em|o|acao)|desist(?:o|i|ir|imos))"
)
_ENCOMENDA: Final = r"(?:encomendas?|pedidos?)"
#: O que diz sem duvida que se quer cancelar: a loja pode agir por isto.
_QUER_CANCELAR: Final = re.compile(
    rf"\b(?:{_FORMAS_DE_CANCELAR}|ja nao quero(?! (?:mais )?nada)|"
    rf"nao (?:vou )?quer\w*(?: \w+){{0,3}} {_ENCOMENDA}|nao preciso (?:mais )?d[ao]s? (?:minhas? |meus? )?{_ENCOMENDA}|"
    rf"(?:esquece|apag\w+|elimin\w+|retir\w+|tir\w+) (?:[ao]s? )?(?:minhas? |meus? )?{_ENCOMENDA})\b"
)
#: KAM-393. «larga o carrinho»: o da conversa, e nao o «carrinho de bebe» que a loja vende.
_LARGA_O_CARRINHO: Final = re.compile(
    r"\b(?<!nao )(?<!nunca )(?:larg|esvazi|limp|apag|elimin|cancel|desist|esquec)\w*(?: [od]o?)?(?: (?:meu|tudo do))? carrinho\b(?! d[eao]s?\b)"
)
#: O que so larga o carrinho: «nao quero mais nada» e «deixa estar» nao mandam cancelar encomenda.
_LARGA: Final = re.compile(
    rf"\b(?:nao quero(?! (?:gastar|esperar|demorar))|deixa estar)\b|{_LARGA_O_CARRINHO.pattern}"
)
#: «nao quero cancelar», «nao cancelem a encomenda», «nunca pedi para cancelar».
_NAO_CANCELAR: Final = re.compile(
    r"\b(?:ja )?(?:nao|nunca)(?: (?:quero|queria|e|era|preciso|precisa|precisam|pedi|vou|vamos))?"
    rf"(?: (?:mais|para|de|que|a|o|me|lhe)){{0,2}} {_FORMAS_DE_CANCELAR}\b"
)


def _sem_a_negacao(texto: str) -> str:
    return _NAO_CANCELAR.sub(" ", sem_acento_minusculo(texto))


def quer_cancelar(texto: str) -> bool:
    """Se o cliente pediu, com todas as letras, para cancelar (KAM-460)."""
    return bool(_QUER_CANCELAR.search(_sem_a_negacao(texto)))


def largou_o_carrinho(texto: str) -> bool:
    """Se o cliente mandou, com todas as letras, largar o carrinho (KAM-393)."""
    return bool(_LARGA_O_CARRINHO.search(_sem_a_negacao(texto)))


def pediu_cancelamento(texto: str) -> bool:
    """Se o cliente pediu para largar o carrinho, por palavras."""
    return quer_cancelar(texto) or bool(_LARGA.search(_sem_a_negacao(texto)))


def nao_quer_cancelar(texto: str) -> bool:
    """Se o cliente disse que **nao** quer cancelar, e mais nada que peca resposta (KAM-460)."""
    resto = _sem_a_negacao(texto)
    return (
        bool(_NAO_CANCELAR.search(sem_acento_minusculo(texto)))
        and "?" not in texto
        and not pediu_cancelamento(texto)
        and intencao_por_regras(resto) not in _RECOMECA
    )


def cancela_na_loja(texto: str) -> bool:
    """Se o «cancelar» e daqui, diga o modelo de guarda o que disser (KAM-460).

    «cancelar» sozinho, ou com a encomenda nomeada. «cancela o voo» fica para o modelo.
    """
    dito = sem_acento_minusculo(texto)
    if not re.search(rf"\b{_FORMAS_DE_CANCELAR}\b", dito):
        return False
    return (
        bool(re.search(rf"\b(?:{_ENCOMENDA}|compras?|carrinho)\b", dito))
        or numero_do_pedido(texto) is not None
        or all(
            p in _SEM_ARTIGO or p in ("nao", "por", "tudo") or re.fullmatch(_FORMAS_DE_CANCELAR, p)
            for p in re.findall(r"[a-z0-9]+", dito)
        )
    )


#: KAM-674. «Ando atrás de uns fones» e «estou à procura de fones» sao «procuro fones», e so depois de um «de» sem artigo
#: definido: «ando atrás do meu pedido» e «estou atrás de vocês» falam de outra coisa.
_ANDA_A_PROCURA: Final = re.compile(
    r"\b(?:ando|andava|andei|estou|tou|to|estava|tava|estamos|andamos)(?: (?:mesmo|aqui|so|ja))? "
    r"(?:(?:atr[aá]s|[aà] procura|em busca) (?:de(?= )|(?=dum|duns))"
    r"|a procurar(?: por)?(?= )(?! (?:o|a|os|as) )|a ver se (?:encontro|arranjo|acho)(?= ))"
    # Quem anda atras de uma pessoa, de uma resposta ou de um pedido nao procura um artigo.
    r"(?!\s*(?:(?:d?um|d?uma|d?uns|d?umas|algum|alguma|[oa]s?) )?(?:voc[eê]s?|v[oó]s|ti|quem|algu[eé]m|pessoa|colega|gente|human[oa]|respons[aá]vel|"
    r"funcion[aá]ri|atendente|operador|gerente|don[oa]\b|ajuda|apoio|respostas?|informa|explica|solu[cç]|contact|n[uú]mero|not[ií]cia|"
    r"encomenda|pedido|entrega|dinheiro|reembolso|trabalho|emprego|loja))\s*",
    re.IGNORECASE,
)


def sem_o_rodeio(texto: str) -> str:
    """O texto com o rodeio de quem anda a procura trocado por «procuro».

    >>> [sem_o_rodeio(t) for t in ("ando atrás de uns fones", "estou à procura duma capa", "ando atrás do meu pedido")]
    ['procuro uns fones', 'procuro duma capa', 'ando atrás do meu pedido']
    """
    return _ANDA_A_PROCURA.sub("procuro ", texto)


def intencao_por_regras(texto: str) -> str | None:
    """A intencao que as regras decidem, ou `None` se nenhuma decidir."""
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(sem_o_rodeio(texto).lower())
    for nome, padrao in _INTENCAO_COMPILADA:
        if padrao.search(normalizado):
            return nome
    return None


#: O que se diz antes de ir ao assunto.
_ANTES: Final = (
    r"^\W*(?:(?:ola|oi|bom dia|boa tarde|boa noite|por favor|pfv|sim|ok|mas|e|entao|olha|desculpa|desculpe|mano|mana|"
    r"chefe|kota|amig[oa]|eu|voces?|ai|la|a loja|aqui|nao|so|tambem|ainda|ja|se|saber|gostava de|gostaria de)\W+)*"
)
#: Uma procura que comeca por o dizer, ou que acaba na pergunta: «tem camisas?», «camisas azuis tem?».
_PROCURA_CLARA: Final = re.compile(
    _ANTES + r"(?:tem|teem|vendem|procuro|ha|quero|queria)\b|\b(?:vendem|procuro|quero)\b|\b(?:tem|teem|ha)\b\W*$"
)
_ONDE_CLARO: Final = re.compile(
    _ANTES + r"(?:onde|qual|quais|a que|em que)\b|\b(?:horario|aberto|fecha\w*|loja|vossa|voces)\b|^\W*(?:\w+\W+){0,3}(?:morada|endereco)\W*$"
)
_SO_LEVAR: Final = re.compile(r"\b(?:quero|queria|vou|posso|podia|quer|querem|queremos) (?:\w+ )?levar\b|\blevo\b")
#: «quanto cobram para deixar em Viana?» pergunta por um servico, e «quanto cobram pela camisa?» por um artigo.
_COBRAM: Final = re.compile(r"\bcobr\w+\b")
_COMPRA_DITA: Final = re.compile(
    rf"\b(?:comprar|compro|encomendar|adiciona\w*|quero (?:um|uma))\b|{_PEDE_UNIDADES}|{_QUER_PEDIR}", re.IGNORECASE
)


def regra_incerta(texto: str, intencao: str | None) -> bool:
    """Se a regra casou com uma palavra solta a meio da frase, e nao com o que a frase pede (KAM-587).

    «a camisa que me deram **tem** um buraco», «dei mal o sitio **onde e** para deixar» e «quanto cobram para
    **levar** ate ao Kilamba» nao sao uma procura, a morada da loja nem uma compra. **So decide se se pergunta
    ao modelo**: sem resposta dele, fica a regra.
    """
    dito = sem_acento_minusculo(sem_o_rodeio(texto))
    if intencao == "produto":
        return _PROCURA_CLARA.search(dito) is None
    if intencao == "info_loja":
        return _ONDE_CLARO.search(dito) is None
    if intencao == "comprar":
        return _COMPRA_DITA.search(dito) is None and _SO_LEVAR.search(dito) is None
    return intencao == "preco_stock" and _COBRAM.search(dito) is not None


_SIM_OU_NAO: Final = re.compile(r"^\W*(?:afinal\W+)?(?:sim|nao)\W*$")


def so_sim_ou_nao(texto: str) -> bool:
    return _SIM_OU_NAO.match(sem_acento_minusculo(texto)) is not None


#: KAM-407. Quem pede o comprovativo **da loja**. «Enviei o comprovativo» e «posso mandar o
#: comprovativo?» falam do papel do banco, que o cliente tem: so vale o pedido a nos, e a ordem so no
#: principio de uma frase («o meu marido ja envia o comprovativo»). O recibo fiscal e a factura sao com a loja.
_PEDE_O_COMPROVATIVO: Final = re.compile(
    r"(?:(?<!nao )\b(?:quero|queria|preciso(?: de)?|ver|receber|segunda via|2a via|onde esta|nao recebi)|"
    r"\bpodem?(?: me)? (?:dar|mandar|enviar|reenviar|passar)(?:-me)?|"
    r"(?:^|[.,;!?\n]|por favor|\be) ?(?:me )?(?:da|de|manda|mande|envia|envie|reenvia|reenvie|passa|passe)(?:-me)?) "
    r"(?:(?:os?|do|um|me|meus?|outra vez|de novo) )*(?:comprovativos?|recibos?)\b"
    r"(?! (?:fiscal|bancario|do banco|de residencia|de morada))"
)
#: As intencoes das regras que um pedido do comprovativo pode tomar: nenhuma perde nada com isso.
DEIXAM_O_COMPROVATIVO: Final = (None, "produto", "encomenda", "pagamento_estado")


def pede_o_comprovativo(texto: str) -> bool:
    return _PEDE_O_COMPROVATIVO.search(sem_acento_minusculo(texto)) is not None


#: KAM-358. Uma mensagem que e **so** saudacao: «ola», «bom dia», «oi, tudo
#: bem?», «boa tarde mano». **Comeca sempre por uma saudacao**: «tudo bem» a meio
#: da conversa e «esta bem», e nao saudacao (achado 8 da revisao). Ancorada nas
#: duas pontas: «ola, tem carregadores?» segue as regras de sempre. Compara-se sem
#: acentos e com as letras repetidas encolhidas («olaa», «bom diaaa»).
_SAUDACAO: Final = re.compile(
    r"^\W*(?:ola|oi|ole|boas|bom dia|boa tarde|boa noite|salve|hello|hi|hey)\b"
    r"(?:\W*(?:ola|oi|bom dia|boa tarde|boa noite|tudo bem|tudo bom|tudo certo|"
    r"como esta|como vai|e ai|consigo|contigo|mano|mana|amigo|amiga|senhor|"
    r"senhora|chefe|irmao|irma|mais velho|pessoal)\b)*\W*$"
)


def e_saudacao(texto: str) -> bool:
    """Se a mensagem e so uma saudacao (KAM-358)."""
    from ...validador.normalizacao import sem_acento

    encolhido = re.sub(r"([a-z])\1+", r"\1", sem_acento(texto.lower()))
    return bool(_SAUDACAO.match(encolhido.strip()))


#: Vale em qualquer turno, como o botao, que fica no ecra.
_PEDE_O_MENU: Final = re.compile(r"^(?:(?:quero|mostra|mostre|ver|abrir|voltar?) )*(?:o |ao )?menu(?: (?:inicial|por favor))*$")
#: KAM-670. Quem pergunta o que a loja vende, sem dizer o que quer. So a mensagem inteira: uma palavra a mais
#: («que produtos têm para bebé?», «o que têm até 2000?») e uma procura, e segue para ela.
_COISAS: Final = r"(?:(?:tipos? de )?(?:produtos|artigos|coisas|cenas)|categorias)"
_ONDE: Final = r"(?: (?:ai|aqui|hoje|na loja|na vossa loja|a venda|para vender|para venda|disponiveis|disponivel|por favor))*"
_VENDEM: Final = r"(?:voces |a loja )?(?:vendem|vendes|vende|comercializam|estao a vender)"
_TEM: Final = r"(?:voces |a loja )?(?:tem|tens|teem|ha)"
_ANTES: Final = (
    r"^(?:(?:ola|oi|bom dia|boa tarde|boa noite|tudo bem|desculpe|entao|por favor) )*"
    r"(?:(?:eu )?(?:quero|queria|gostava de|gostaria de|posso|podia) saber )?"
)
_MOSTRA: Final = (
    r"(?:(?:eu|voces|quero|queria|posso|podia|pode|podes|podem|gostava de|gostaria de|me|ver|vejo|mostrar|mostra|mostre|mostrem"
    r"|abrir|abre|tem|tens|teem|ha) )*"
)
_TODOS: Final = r"(?: (?:todo|todos|todas|completo|da loja|que (?:tem|teem|vendem)|disponiveis))*"
#: Fala da loja inteira, haja ou nao um carrinho.
_PERGUNTA_O_QUE_VENDE: Final = re.compile(
    _ANTES + "(?:"
    rf"o que (?:e que )?(?:{_VENDEM}(?: a loja)?{_ONDE}|{_TEM}(?= (?:ai|na|a venda|para|disp)){_ONDE}|(?:voces|a loja) (?:tem|teem))"
    rf"|(?:que|quais|quais os|quais sao os|quais as|quais sao as) {_COISAS} (?:e que |que )?(?:{_VENDEM}|{_TEM}){_ONDE}"
    rf"|(?:quais sao|quais) (?:os|as) (?:vossos |vossas |seus |suas )?{_COISAS}{_ONDE}"
    rf"|{_VENDEM} o que{_ONDE}|{_TEM} o que{_ONDE}|qual e o (?:vosso |seu )?catalogo"
    rf"|{_MOSTRA}(?:(?:mandar|manda|mande|mandem|enviar|envia|envie|enviem)(?: me)? )?(?:(?:o|a|um|uma|vosso|teu|seu) )*"
    rf"(?:catalogo|lista (?:de|dos) produtos){_TODOS}{_ONDE}"
    rf"|(?:{_MOSTRA}(?:ver|mostrar|mostra|mostre|mostrem)(?: me)? )o que (?:voces |a loja )?(?:vendem|vende|tem|teem){_ONDE}"
    r")$"
)
#: «ver os produtos», «os artigos todos»: com um carrinho ou um pedido em conversa podem ser os dele, e nao se adivinha.
_VER_OS_PRODUTOS: Final = re.compile(
    _ANTES + _MOSTRA + rf"(?:(?:o|os|as|um|vosso|vossos|vossas|teu|seu|seus|todos|todas) )*{_COISAS}{_TODOS}{_ONDE}$"
)
#: So a mensagem inteira: «volta da igreja» e uma morada.
_QUER_VOLTAR: Final = re.compile(r"^(?:(?:quero|queria|posso|como) )*(?:voltar?|sair|anterior)(?: (?:atras|para tras|ao inicio|por favor))*$")
#: KAM-671. O mesmo sem «sair», e com o que se diz a volta.
_RECUA: Final = re.compile(
    r"^(?:(?:ola|oi|mano|mana|chefe|kota|amig[oa]|por favor|nao|espera|afinal|quero|queria|posso|como|pode|podes|podemos) )*"
    r"(?:volta|voltar|volte|voltem|voltamos|recuar|recua|recue|(?:o )?(?:passo|ecra) anterior|anterior)"
    r"(?: (?:atras|para tras|ao inicio|um passo|(?:ao|para o) (?:meu )?carrinho|(?:ao|para o) (?:passo )?anterior|(?:a|para a) (?:pergunta )?anterior|por favor|pf|pfv|faz favor|mano|mana|chefe|kota))*$"
)


#: KAM-672. So a mensagem inteira, com o que se diz antes e depois dela.
_A_QUEM: Final = (
    r"^(?:(?:ola|oi|bom dia|boa tarde|boa noite|tudo bem|desculpe?|entao|mas|afinal|olha|e|por favor|mano|mana|chefe|kota|amig[oa]) )*"
)
_NO_FIM: Final = r"(?: (?:ne|nao e|nao|certo|afinal|mano|mana|chefe|kota|por favor))*$"
_TU: Final = r"(?:(?:tu|voces?|este (?:assistente|chat|numero|whatsapp)|o assistente) )?"
_SABE: Final = r"(?:sabes?|sabem|podes?|podem|consegues?|conseguem)"
_O_QUE_FAZES: Final = re.compile(
    _A_QUEM + r"(?:"
    r"(?:o )?que (?:e que )?" + _TU + _SABE + r"(?: me)?(?: (?:fazer|ajudar))?(?: (?:por mim|para mim|aqui))?"
    r"|(?:o )?que (?:e que )?" + _TU + r"faz(?:es|em)?(?: (?:aqui|por aqui))?"
    r"|(?:em que|no que|como) (?:e que )?" + _TU + r"(?:me )?" + _SABE + r"(?: me)? ajudar(?: me)?"
    r"|" + _TU + r"(?:me )?(?:podes?|podem)(?: me)? ajudar(?: me)?|ajuda"
    r"|(?:para|pra) que (?:e que )?(?:isto )?serves?(?: (?:isto|este (?:chat|numero|assistente|whatsapp)))?"
    r"|como (?:e que )?(?:(?:isto|isso) )?funciona(?: (?:isto|isso|por aqui|aqui|a loja|este (?:chat|numero|assistente|whatsapp)|o assistente))?"
    r")" + _NO_FIM
)
#: O que, com um artigo a vista, ainda so pode ser dito a quem responde: «o que faz?» e «como funciona isto?» nao.
_DITO_A_MIM: Final = re.compile(
    r"\b(?:sabes|podes|podem|consegues|fazes|fazem|serves|tu|voces?|assistente|chat|numero|whatsapp|loja|por aqui|ajuda|ajudar)\b"
)
_MAQUINA: Final = (
    r"(?:(?:um|uma|mesmo|alguma?) )*"
    r"(?:robos?|robots?|bots?|chatbot|maquinas?|computador|ia|inteligencia artificial|assistente virtual|pessoas?|humano|gente|automatic[oa])"
    r"(?: (?:ou|com|um|uma|robo|robot|bot|maquina|pessoa|humano|de verdade|a serio|real|verdadeira?|automatic[oa]))*"
)
_FALO: Final = r"(?:eu )?(?:estou a falar|estou falando|to a falar|tou a falar|falo)"
_ES_UM_ROBO: Final = re.compile(
    _A_QUEM + r"(?:"
    r"(?:(?:isto|isso|aqui|tu|voces?|vc|quem (?:fala|responde|escreve)|sera que) )*(?:e|es|sao|sera) " + _MAQUINA +
    r"|(?:sera que )?" + _FALO + r" com (?:quem|alguem|" + _MAQUINA + r")|com quem (?:e que )?" + _FALO +
    r"|quem (?:es(?: tu)?|e voce|(?:e que )?(?:esta|ta) (?:ai|a falar|a responder)|(?:e que )?(?:fala|responde))(?: (?:comigo|ai|aqui))*"
    r"|(?:tem|ha|esta|ta) (?:ai |aqui )?alguem(?: (?:ai|aqui|a responder))?"
    r")" + _NO_FIM
)


def pergunta_por_quem_responde(texto: str, *, com_artigo: bool = False) -> str | None:
    """`o_que_faco`, `sou_automatico`, ou `None` se a frase nao pergunta por quem responde (KAM-672).

    `com_artigo`: ha um artigo a vista, e «para que serve?» ou «isto é uma máquina?» podem ser sobre ele.
    """
    dita = frase_limpa(texto)
    if _O_QUE_FAZES.match(dita):
        return None if com_artigo and not _DITO_A_MIM.search(dita) else "o_que_faco"
    if _ES_UM_ROBO.match(dita):
        return None if com_artigo and re.search(r"\b(?:maquinas?|computador|automatic[oa])\b", dita) else "sou_automatico"
    return None


def pede_o_menu(texto: str) -> bool:
    return bool(_PEDE_O_MENU.match(frase_limpa(texto)))


def pergunta_o_que_vende(texto: str, *, ja_escolheu: bool = False) -> bool:
    """«o que vendem?», «que produtos têm?», «mostra o catálogo», e mais nada na mensagem (KAM-670).

    Num lote, uma saudacao ou uma cortesia ao lado nao conta, e duas perguntas na mesma mensagem sao duas. Com `ja_escolheu`,
    «ver os artigos» pode falar do carrinho.
    """
    linhas = [
        linha for linha in texto.replace("?", "?\n").split("\n")
        if frase_limpa(linha) and not e_saudacao(linha) and not _CORTESIA.match(sem_acento_minusculo(linha)) and frase_limpa(linha) != "tudo bem"
    ]
    return bool(linhas) and all(_pergunta_o_que_vende(linha, ja_escolheu) for linha in linhas)


def _pergunta_o_que_vende(linha: str, ja_escolheu: bool) -> bool:
    dita = re.sub(r"^oque\b", "o que", re.sub(r"\bq\b", "que", frase_limpa(linha)))
    if _PERGUNTA_O_QUE_VENDE.match(dita) or (not ja_escolheu and _VER_OS_PRODUTOS.match(dita)):
        return True
    # «o que têm?» fala da loja; «o que tem?», sem o acento, tambem pode ser do artigo que esta a vista.
    return dita in ("o que tem", "o que e que tem") and "têm" in linha.lower()


def quer_voltar(texto: str) -> bool:
    return bool(_QUER_VOLTAR.match(frase_limpa(texto)))


def recua(texto: str) -> bool:
    """«voltar», e nao «sair», que tambem pode ser largar a compra (KAM-671)."""
    return bool(_RECUA.match(frase_limpa(texto)))


#: KAM-358. As palavras de um pedido de compra que **nao** nomeiam artigo:
#: «quero comprar 1», «levo esse», «sim, quero duas». Uma palavra fora desta
#: lista (e que nao seja so digitos) e um artigo nomeado — «tv», «pc» e «ps5»
#: tambem (achado 1 da revisao) — e a pesquisa que o nao encontrou continua a
#: dizer `NOT_FOUND`.
_SEM_ARTIGO: Final = frozenset(
    "quero queria comprar compro levar levo encomendar encomendo pedir adiciona "
    "adicionar mais esse essa este esta isso isto desse dessa deste desta entao "
    "sim pode ser favor por pfv um uma dois duas tres quatro cinco seis sete oito "
    "nove dez unidade unidades caixa caixas par pares mesmo mesma tambem agora "
    "ele ela dele dela artigo produto ok okay quantidade o a os as de do da dos "
    "das e me eu se so no na pra para com faz favor ja manda mande preciso queremos "
    "apenas umas uns ou sao seriam ate cerca unid dessas desses destas destes delas deles".split()
) | PALAVRAS_DE_QUANTIDADE


def nomeia_artigo(texto: str) -> bool:
    """Se o texto nomeia um artigo, por exclusao das palavras de compra (KAM-358)."""
    from ...validador.normalizacao import sem_acento

    palavras = re.findall(r"[a-z0-9]+", sem_acento(texto.lower()))
    return any(
        not re.fullmatch(r"x?\d+x?", p) and p not in _SEM_ARTIGO for p in palavras
    )


#: KAM-358. Um pedido de compra sem artigo que **so** a oferta anterior completa:
#: «quero esse», «sim, quero», «levo», ou um numero solto depois do passo seguinte
#: (achado 3 da revisao). As regras davam-nos a `produto` ou a nada.
_COMPRA_DA_OFERTA: Final = re.compile(
    r"^\W*(?:\d{1,4}|(?:sim|ok|okay|quero|queria|levo|pode ser)\b.*)\W*$", re.DOTALL
)


def sem_acento_minusculo(texto: str) -> str:
    from ...validador.normalizacao import sem_acento

    return sem_acento(texto.lower()).strip()


#: Uma mensagem que pergunta em vez de pedir: «2 camisas quanto custam?», «tem 3 dessas».
_PERGUNTA: Final = re.compile(
    r"\?|\b(?:precos?|custa\w*|quanto\w*|tem|teem|ha|vendem|disponivel|stock|saber)\b"
)

#: Uma mensagem que fala de uma compra ja feita, ou de outra coisa: «2 camisas vieram
#: rasgadas», «3 vezes tentei ligar», «10 clientes reclamaram». Nao e uma compra nova.
_NAO_E_PEDIDO: Final = re.compile(
    r"\b(?:nao|nunca|cheg\w+|vieram|veio|vinham|rasgad\w*|errad\w*|estragad\w*|partid\w*|"
    r"defeit\w*|troc\w+|devol\w+|reclam\w*|receb\w*|falt\w+|problema\w*|querem|tentei|liguei|"
    r"comprei|encomendei|paguei|estou|estao)\b"
    # Contado, e nao so dito: «bom dia» nao e «3 dias».
    rf"|\b(?:\d+|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'e'}))})\s+(?:{_NAO_SE_VENDE})\b"
)
_PEDE_ARTIGO: Final = re.compile(r"\b(?:quero|queria|queremos|preciso|precisamos)\b")


def compra_pela_quantidade(texto: str, *, com_carrinho: bool = False) -> bool:
    """Se o texto e uma compra porque diz o artigo **e** quantos (KAM-426).

    «200 camisas azuis» nao tem verbo, e «quero a camisa azul» seguido de «duas» so tem o
    «quero», que as regras dao a `produto`. Uma pergunta nao e compra. So `com_carrinho` e que «e um cabo» junta (KAM-639).
    """
    normalizado = sem_acento_minusculo(texto)
    return (
        not _PERGUNTA.search(normalizado)
        and not _NAO_E_PEDIDO.search(normalizado)
        and nomeia_artigo(texto)
        and (
            comeca_por_quantidade(texto, com_carrinho=com_carrinho)
            or (
                # Mais de uma: «preciso de uma prenda» e uma pergunta, e «uma» e artigo.
                bool(_PEDE_ARTIGO.search(normalizado))
                and (ler_quantidade(texto).valor or 0) > 1
            )
        )
    )


#: O resumo do carrinho, pedido por escrito: «ver carrinho», «quanto fica tudo?», «finalizar».
_VER: Final = re.compile(
    r"\b(?:ver|mostra\w*) (?:o )?(?:meu )?carrinho\b|\bo que (?:tenho|esta) no (?:meu )?carrinho\b|"
    r"^\W*(?:o )?(?:meu )?carrinho\W*$|\bquanto (?:fica|e|da|custa) (?:isso )?(?:tudo|ao todo)\b|"
    r"\bquanto (?:fica|e|da) (?:o )?total\b|"
    r"^\W*(?:quero )?(?:finaliz\w+|confirm\w+|fechar?|concluir)(?: (?:a compra|o pedido|a encomenda))?\W*$|"
    # KAM-639: «pronto é só isso», «não, é tudo», «nada mais, obrigado».
    r"^\W*(?:(?:pronto|ok|nao|quero|e|sim|entao|por (?:agora|hoje|enquanto))\W+)*"
    r"(?:mais nada|nada mais|so isso|(?:(?:es)?ta )?tudo|pronto)"
    r"(?:\W+(?:mesmo|por (?:agora|hoje|enquanto)|por favor|pfv|(?:muito )?obrigad[oa]))*\W*$"
)
#: O que pode sobrar a volta de um pedido do resumo sem pedir mais nada: «ok, e quanto fica tudo?».
_LIGA: Final = re.compile(r"^(?:(?:e|ok|sim|entao|agora|ja|afinal|por favor|pfv|obrigad[oa])\W*)*$")


def so_pede_o_resumo(texto: str) -> bool:
    """Se a mensagem pede o resumo do carrinho, e mais nada (KAM-638)."""
    if quer_pagar_o_carrinho(texto):
        return True  # «vou pagar» ao lado de uma compra: o total e o «Confirmar» estao no mesmo resumo
    dito = sem_acento_minusculo(texto)
    resto = _VER.sub(" ", dito).strip(" ,.;:!?\n")
    return bool(_VER.search(dito)) and (bool(_LIGA.match(resto)) or e_saudacao(resto))


_COMPILADO_POR_PAGAR: Final = re.compile(f"{_POR_PAGAR}|{_VOU_PAGAR}")


def fala_do_que_falta_pagar(texto: str) -> bool:
    """«quanto falta pagar?» e «vou pagar logo» (KAM-640). Nao diz que pagou: isso e do `declarou_pagamento`."""
    return bool(_COMPILADO_POR_PAGAR.search(sem_acento_minusculo(texto))) and not declarou_pagamento(texto)


_DO_CARRINHO_A_VISTA: Final = re.compile(
    rf"{_VOU_PAGAR}|\W*(?:(?:ok|sim|e|entao|ola|bom dia|boa tarde|boa noite|mas|afinal|agora)\W+)*{_QUANTO_DEVO}"
)


def quer_pagar_o_carrinho(texto: str) -> bool:
    """As mesmas frases com um carrinho por confirmar: o total e o «Confirmar» dele estao no resumo."""
    return _DO_CARRINHO_A_VISTA.fullmatch(sem_acento_minusculo(texto)) is not None


#: O que se diz de um artigo sem dizer qual.
_QUALQUER: Final = (
    r"(?:(?:o|a|os|as|um|uma|uns|umas|de|do|da|e|que|qual|quais|quanto|custa|custam|sao|ha|tem|teem|vendem|quero|queria|procuro|mostra\w*|ver|me|"
    r"alguma?s?|algo|qualquer|coisas?|artigos?|produtos?|cenas?|loja|ai|aqui|voces|vosso|vossos|preciso|gostava|para|comprar|levar|"
    r"bom|boa|dia|tarde|noite|ola|por|favor|pfv|entao|e|so|mas|mesmo|possivel|todos?|barat\w+)\W+)*"
)
_MAIS_BARATO: Final = re.compile(
    rf"^\W*{_QUALQUER}(?:mais (?:barat\w+|em conta|economic\w+)|precos? mais baixos?|menor(?:es)? precos?)(?:\W+(?:de todos?|que (?:tem|teem|ha|vendem)|que tenham?|da loja|ai|aqui|possivel|por favor|pfv))*\W*$"
)
_ATE_QUANTO: Final = re.compile(
    rf"^\W*{_QUALQUER}(?:ate|no maximo|abaixo de|menos de|por menos de)(?: aos?| uns)? (?P<valor>.+?)\W*$"
)
#: «tem até 128?» fala da memoria de um telefone. Com «Kz», ou por escrito de outra forma, e dinheiro.
_DE_MEMORIA: Final = frozenset({"128", "256", "512"})
_SO_O_VALOR: Final = re.compile(r"^(\d{1,3}(?:[. ]\d{3})+|\d{3,9})$")


def so_pelo_preco(texto: str) -> tuple[int | None] | None:
    """`(tecto em unidade menor,)` de «alguma coisa até 2000», `(None,)` de «o mais barato» (KAM-641).

    `None` se a mensagem nomeia um artigo, que e uma pesquisa como outra, ou fala de outra moeda. Um
    valor sem moeda e em kwanzas: quem escreve «até 2000» numa loja daqui nao fala de outra coisa.
    """
    from kamba_core.idx.numeros import extrair_restricoes, por_extenso

    dito = " ".join(sem_acento_minusculo(texto).split())
    if _MAIS_BARATO.match(dito):
        return (None,)
    achado = _ATE_QUANTO.match(dito)
    if achado is None:
        return None
    valor = achado["valor"]
    if valor in _DE_MEMORIA:
        return None
    if (so := _SO_O_VALOR.match(valor)) is not None:
        return (int(re.sub(r"\D", "", so[1])) * 100,)
    for palavras in (valor.split(), por_extenso(valor.split())):
        restricoes, resto = extrair_restricoes(["ate", *palavras])
        if restricoes.max_preco_minor and not resto:
            return (restricoes.max_preco_minor,)
    return None


#: KAM-641. «faz desconto?», «tem como baixar o preço?». Quem da um desconto e a loja, e nunca o assistente.
_PEDE_DESCONTO: Final = re.compile(
    r"\b(?:descontos?|descontinho|abatimento)\b|\b(?:baix\w+|reduz\w*|diminu\w+|melhor\w*)(?: \w+){0,2} precos?\b|\bprecos? (?:melhor|mais baixo)\b"
)


#: O que se diz a volta de um desconto sem nomear um artigo. Uma palavra de fora e um artigo, e o artigo mostra-se.
_A_VOLTA_DO_DESCONTO: Final = frozenset(
    "faz fazem fazes fazer fazia fazem-me da dao das dar dariam tem teem ha existe algum alguma alguns nenhum pode podem podes podia podiam consegue "
    "conseguem como se nao sim me nos lhe um uma uns o a os as de do da dos das no na nos nas ao com em para por pelo pela preco precos valor qual "
    "que quero queria gostava voces voce vosso isso isto esse essa este esta esses essas dele dela disso disto tudo todos compra quantidade levar "
    "comprar eu levo se dois duas tres varios varias muitos muitas mais grande pequeno pequenino bom boa possivel favor ola dia tarde noite obrigado "
    "obrigada ai aqui loja cliente clientes mim e so mesmo entao mas ainda hoje agora cento depois antes pagar pagamento dinheiro vista promocao "
    "promocoes ou ja tambem um pouco pouquinho bocado bocadinho negociar negociavel".split()
)


def pede_desconto(texto: str) -> bool:
    """«faz desconto?». Com um artigo nomeado, «quero a saia com desconto», mostra-se o artigo e o preco dele."""
    dito = sem_acento_minusculo(texto)
    if not _PEDE_DESCONTO.search(dito) or re.search(r"\b(?:quanto|custa\w*)\b", dito):
        return False
    if re.search(r"\b[nd]?(?:est|ess)[ae]s?\b", dito):
        return True  # «têm desconto nesta camisa?»: fala da que ja viu, com o preco dela
    return all(p in _A_VOLTA_DO_DESCONTO for p in re.findall(r"[a-z]+", _PEDE_DESCONTO.sub(" ", dito)))


def e_uma_compra(texto: str, *, com_carrinho: bool = False) -> bool:
    return intencao_por_regras(texto) == "comprar" or compra_pela_quantidade(texto, com_carrinho=com_carrinho)


def sem_o_resumo(textos: list[str], *, com_carrinho: bool = False) -> list[str]:
    """As mensagens de um lote com uma compra, sem as que so pedem o resumo (KAM-638).

    A compra acaba nele. «quanto fica tudo?» ao lado de «quero 1 cabo» ia a pesquisa com o
    artigo, ou passava a frente da compra, que ficava por fazer.
    """
    restam = [t for t in textos if not so_pede_o_resumo(t)]
    return restam if any(e_uma_compra(t, com_carrinho=com_carrinho) for t in restam) else textos
