"""O que o cliente diz de um pedido que ja fez, e as despedidas, por regras e sem modelo (KAM-583).

O `quero` das regras do `classify` e uma procura, o `quanto` um preco e a `morada` a da loja. Certo
antes da compra; depois dela, «quero pagar», «quero devolver» e «quero mudar a morada» falam do
pedido. Le-se aqui primeiro, e so o que nao deixa duvida: a compra e o artigo nomeado ficam onde
estavam.

**Nada daqui passa a conversa a um colega**: oferece-o numa pergunta. Fora do assistente os avisos do
pedido ficam guardados (KAM-475), e quem diz «obrigado» ou «ok» nao pediu isso.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from .leitura import _texto_do_turno, e_saudacao, pediu_cancelamento, sem_acento_minusculo

DESPEDIDA, PAGAR, TAXA, CONTACTO = "despedida", "pagar", "taxa", "contacto"
POS_VENDA, MUDAR_A_ENTREGA, CORRIGIR_DADOS = "pos_venda", "mudar_a_entrega", "corrigir_dados"
#: KAM-641. Nao vem daqui: le-o o `classify`, depois de ver se ha um orcamento a negociar com o dono.
DESCONTO: Final = "desconto"
#: KAM-642. Tambem do `classify`, que sabe se o carrinho e para entregar.
DIA_DA_ENTREGA: Final = "dia_da_entrega"
#: Os que se respondem com um texto fixo, pelo `safe_reply`.
COM_TEXTO: Final = (DESPEDIDA, POS_VENDA, MUDAR_A_ENTREGA, CORRIGIR_DADOS, DESCONTO, DIA_DA_ENTREGA)

#: A palavra que o modelo devolve -> o assunto. O modelo so escolhe: quem responde e o codigo.
DO_MODELO: Final = {
    "despedida": DESPEDIDA,
    "pagar": PAGAR,
    "taxa_entrega": TAXA,
    "pos_venda": POS_VENDA,
    "mudar_entrega": MUDAR_A_ENTREGA,
    "corrigir_dados": CORRIGIR_DADOS,
}

#: Quem quer comprar compra primeiro, fale do que falar.
_COMPRA: Final = re.compile(r"\b(?:comprar|compro|levar|levo|encomendar|pedir)\b")

#: Agradecer, concordar ou despedir-se, **e mais nada**. O que sobra depois de tirar isto e outra conversa.
_DESPEDE: Final = re.compile(
    r"\b(?:(?:muito |muitissimo )?obrigad[oa]s?|obg|obrigadinh[oa]|agradecid[oa]|agradeco|grat[oa]|valeu|"
    r"tchau|xau|adeus|ate (?:logo|ja|amanha|breve|a proxima|mais(?: logo| tarde)?)|"
    r"(?:bom|boa|bons|boas) (?:trabalho|dia|tarde|noite|semana|fim de semana|continuacao|festas)|"
    r"feliz (?:natal|ano novo)|igualmente|"
    r"ok|okay|okey|esta (?:bem|bom|certo)|ta (?:bem|bom|certo)|tudo (?:bem|bom|certo)|certo|certinho|combinado|"
    r"perfeito|optimo|otimo|excelente|fixe|entendi|percebi|entendido|percebido|"
    r"era (?:so|tudo)(?: isso)?|e (?:so|tudo)(?: isso)?|(?:por agora )?mais nada)\b"
)
_A_VOLTA: Final = re.compile(
    r"\b(?:e|pel[oa]|pelos|pela|por|de|da|do|a|o|ai|entao|ja|eu|muito|mesmo|sim|nada|tudo|para|voce|voces|si|"
    r"ajuda|atencao|atendimento|informacao|resposta|servico|senhor|senhora|mano|mana|amig[oa]|chefe|kota)\b"
)
_LETRA: Final = re.compile(r"[a-z0-9]")

_MANDA: Final = (
    r"(?:(?:(?:me|nos) )?(?:(?:pode|podem|podes|podia|podiam) )?(?:me )?(?:mand|envi|pass)(?:a|e|em|ar)(?:[- ]me)?|(?:me )?(?:da|dar|diz|diga)(?:[- ]me)?)"
)
_PAGAR: Final = re.compile(
    r"^\W*(?:(?:ola|bom dia|boa tarde|boa noite|sim|ok|mas|e|entao)\W+)*(?:"
    r"(?:(?:eu|ja|agora|quero|queria|gostava de|gostaria de|vou|posso|preciso de|preciso|ver|saber|como|onde|quando|e|que|"
    r"faco|fazer|se|para|nao|consigo|estou a conseguir|tenho|temos|de|ate) )+(?:pagar|pago|paga)"
    r"|(?:ate quando|ate que (?:horas?|dia)|quanto tempo|que prazo|qual (?:e )?o prazo|quantas horas)\b[\w ]*\bpag(?:ar|amento)"
    rf"|(?:qual (?:e )?(?:o|a|os)|quais sao os|quero (?:o|a|os)|{_MANDA} (?:o|a|os|as)|preciso d(?:o|a|os)|onde esta (?:o|a)) (?:vosso |vossa |vossos |vossas |seu |sua )?"
    r"(?:iban|nib|conta(?: bancaria)?|numero da conta|referencia(?: de pagamento)?|entidade|coordenadas bancarias|dados (?:bancarios|da conta|de pagamento|para \w+))"
    r"(?: (?:(?:para|da loja)(?: \w+){0,2}|d[eo] pagamento|do pedido|de (?:voces|\w*\d\w*)))?"
    # KAM-681. «pra onde transfiro?», e por que meios se paga.
    r"|(?:(?:pra|para|a|p|em) )?(?:onde|que conta|qual conta) (?:e que )?(?:(?:eu|posso|devo|tenho de|tenho que|faco|se) )*"
    r"(?:(?:transfiro|transferir|transfere|deposito|depositar|deposita|a transferencia)(?: o dinheiro| o valor)?"
    r"|o pagamento|(?:mando|mandar|envio|enviar) (?:a transferencia|o dinheiro|o valor|o pagamento))"
    r"|como (?:e que )?(?:(?:eu|posso|faco|fazer|se faz|para) )+(?:a transferencia|o pagamento|o deposito|transferir|depositar)"
    rf"|(?:(?:{_MANDA}|tem|e) )?(?:o )?(?:vosso )?(?:iban|nib)|coordenadas bancarias|(?:os )?dados (?:bancarios|para (?:transferencia|a transferencia|transferir|pagar|o pagamento))"
    r"|(?:(?:que|quais|qual) (?:sao )?(?:as |os |a |o )?|(?:as|os) )?(?:formas?|meios?|metodos?|modos?) de pagamento"
    r"(?: (?:e que )?(?:ha|tem|teem|aceitam|voces tem|voces aceitam|existem))?"
    r"|(?:(?:voces )?aceitam|(?:da|posso) (?:para |pra )?pagar (?:com|por|em|no|via)|(?:da|posso) (?:para |pra )?fazer)"
    r" (?:a |o )?(?:transferencia(?: bancaria)?|multicaixa(?: express)?|express|numerario|dinheiro|cash|tpa|cartao)(?: na (?:loja|entrega))?"
    r"|tem (?:tpa|multicaixa(?: express)?)|(?:da|posso) (?:para |pra )?pagar (?:na (?:loja|entrega)|a entrega|quando (?:receber|chegar))"
    r")(?:[ ,]+(?:mano|mana|chefe|kota|pf|pff|sff|se faz favor|obrigad[oa]|ai|voces|o|a|agora|ja|meu|minha|esse|essa|este|esta|pedido|encomenda|por favor|com|tudo|isto|isso|la))*\W*$"
)

#: KAM-681. Nao pedem os dados para pagar: o prazo, ou o que correu mal, le-se no pedido.
_SEM_PEDIR_OS_DADOS: Final = re.compile(r"\b(?:ate (?:quando|que)|quando|quanto tempo|prazo|quantas horas|nao|ja pag(?:o|uei))\b")

_DIZ_O_MEIO: Final = re.compile(
    r"\b(?:formas?|meios?|metodos?|modos?) de pagamento\b|\b(?:aceitam|(?:da|posso) (?:para |pra )?pagar (?:com|por|em|no|na|a|via|quando)|"
    r"(?:da|posso) (?:para |pra )?fazer)\b|\btem (?:tpa|multicaixa)\b"
)

#: KAM-669. «quero acertar as contas» tambem e o que diz quem ameaca, e o modelo toma-o por perigo. **E a mensagem toda**, sem
#: «vou» e sem «com ele»: o que fica de fora continua a perguntar-se, e um emoji tambem, porque uma faca muda o que ela diz.
_ACERTA_AS_CONTAS: Final = re.compile(
    r"^[\s.,;:!?…-]*(?:(?:ola|bom dia|boa tarde|boa noite)[\s.,;:!?…-]+)?(?:quero|queria|posso|preciso de|preciso|como posso|como faco para|da para|da pra)"
    r" (?:acertar|saldar) (?:a|as|a minha|as minhas) contas?(?: d[oa] (?:pedido|encomenda))?(?: como)?(?: por favor)?[\s.,;:!?…-]*$"
)

#: O que so uma pessoa da loja resolve. «livro de facturas» e um artigo.
_DEVOLVE_OU_RECLAMA: Final = re.compile(
    r"\b(?:devolver|devolvo|devoluc\w+|devolvam|devolvem|reembols\w+|dinheiro de volta|meu dinheiro|"
    r"reclamar|reclamo|reclamac\w+|queixa|queixar)\b"
)
_FACTURA: Final = re.compile(
    r"\b(?:quero|queria|preciso|precisava|podem?|manda\w*|mande\w*|envi\w+|passa\w*|passe\w*|emit\w+|dao|da-me|falta|recebi|tem|teem)\b"
    r"[\w ]*?\b(?<!de )(?:fact?uras?|recibo fiscal)\b"
    r"|\b(?:preciso|precisava|gostava|gostaria) d(?:e|e uma|a|a minha|uma) fact?uras?\b"
)
_ARTIGO_DE_PAPEL: Final = re.compile(r"\b(?:livros?|blocos?|papel|impressoras?|maquinas?|modelos?) d?[aeo]?s? ?fact?uras?\b")
_VEIO_MAL: Final = re.compile(
    r"\b(?:cheg\w+|veio|vieram|recebi|recebemos|trouxeram|entregaram|mandaram)\b[\w ,]*?"
    r"\b(?:estragad\w*|partid\w*|rasgad\w*|errad\w*|trocad\w*|avariad\w*|danificad\w*|com defeito|defeituos\w*|"
    r"incomplet\w*|a menos|outr[oa] (?:artigo|produto|cor|tamanho))\b"
)

_MUDA: Final = r"(?:mud|troc|alter|corrig|corrij|actualiz|atualiz|rectific|retific)\w*"
_SITIO: Final = (
    r"(?:morada|endereco|ponto(?: de levantamento)?|sitio|local(?: (?:de|da) entrega)?|zona|bairro|"
    r"entrega|levantamento)"
)
_MUDA_A_ENTREGA: Final = re.compile(
    rf"\b{_MUDA}(?: \w+){{0,3}}? {_SITIO}\b"
    r"|\b(?:minha |a )(?:morada|entrega|zona) (?:esta|ficou|foi|e|mudou|vai)(?: \w+)?(?: (?:errad[oa]|mal|outra|para))?\b"
    r"|\b(?:enganei-me|errei)(?: \w+){0,2} (?:morada|endereco|zona|bairro|ponto)\b"
)
#: «a morada da loja esta errada no mapa», «mudaram de morada?»: a da loja.
_DA_LOJA: Final = re.compile(r"\b(?:da|d[ae] vossa|vossa) (?:loja|morada)\b|\bmudaram\b")

_DADOS: Final = (
    r"(?:meus? dados|meu nome|nome|(?:meu |o )?(?:numero|telefone|contacto|email|e-mail|nif)|telemovel)"
)
_CORRIGE_DADOS: Final = re.compile(
    rf"\b(?:{_MUDA}(?: (?:o|os|a|as|no|do))?|mudei de) {_DADOS}\b(?! d[oae]s? (?:pedido|encomenda|conta|cartao))"
    r"|\bmeu (?:nome|numero|telefone|email|nif) (?:esta|ficou) (?:errado|mal)\b"
)

#: A pergunta e pela taxa, e nao por um artigo com entrega: entre uma coisa e a outra so ha palavras de ligacao.
_TAXA: Final = re.compile(
    r"\b(?:quanto|preco|precos|valor|taxa|taxas|custo|custa|custam|cobram)\b"
    r"(?: (?:e|custa|custam|fica|ficam|cobram|pago|paga|se|que|me|vao|cobrar|pela|pelas|por|para|a|o|as|os|de|da|das|do|"
    r"taxa|taxas|preco|valor|custo|fazer|vossa|vossas|cada))* (?:entregas?|entregar|envio|domicilio|transporte|frete)\b"
)
_ENTREGAM_EM: Final = re.compile(
    r"\b(?:(?:fazem|teem|tem|ha|fazer) (?:entregas?|envios?)|entregam)\b"
    r"(?: (?:ao domicilio|em casa|tambem|aqui|ca|em|no|na|nos|nas|para|ate|ao|a)(?: [\w'-]+){0,3})?\W*$"
)
_TEMPO: Final = re.compile(r"\b(?:tempo|horas?|quando|dias?|demora\w*|prazo|hoje|amanha|domingos?|sabados?|feriados?)\b")

_CONTACTO: Final = re.compile(
    r"\b(?:contactos?|telefones?|numeros?)(?: de telefone)? (?:da|d[ae] vossa) loja\b|\b(?:vosso|vossos) (?:contactos?|telefones?|numeros?)\b"
)


def so_se_despediu(texto: str) -> bool:
    """Se tudo o que se escreveu e um agradecimento, um «esta bem» ou uma despedida. Emojis contam por nada."""
    if "?" in texto:
        return False
    dito = sem_acento_minusculo(texto)
    if not _LETRA.search(dito):
        # So sinais: um «👍» acena, e um «...» nao diz nada.
        return re.search("[\U0001F44C\U0001F44D\U0001F64F\U0001F64C\U0001F91D\U0001F60A\u2764\u2705]", texto) is not None
    if not _DESPEDE.search(dito) or e_saudacao(texto):
        return False
    return _LETRA.search(_A_VOLTA.sub(" ", _DESPEDE.sub(" ", dito))) is None


def agradeceu(texto: str) -> bool:
    return re.search(r"\b(?:obrig|obg|agrad|grat[oa]\b|valeu)", sem_acento_minusculo(texto)) is not None


def assunto(texto: str) -> str | None:
    """De que fala a mensagem, ou `None` se e das regras de sempre."""
    dito = " ".join(sem_acento_minusculo(texto).split())
    if not dito or pediu_cancelamento(texto):
        return None
    if _TAXA.search(dito) and not _TEMPO.search(dito):
        return TAXA
    if _COMPRA.search(dito):
        return None
    if _ENTREGAM_EM.search(dito) and not _TEMPO.search(dito):
        return TAXA
    if _PAGAR.match(dito):
        return PAGAR
    if (
        _DEVOLVE_OU_RECLAMA.search(dito)
        or _VEIO_MAL.search(dito)
        or (_FACTURA.search(dito) and not _ARTIGO_DE_PAPEL.search(dito))
    ):
        return POS_VENDA
    if _CORRIGE_DADOS.search(dito):
        return CORRIGIR_DADOS
    if _MUDA_A_ENTREGA.search(dito) and not _DA_LOJA.search(dito):
        return MUDAR_A_ENTREGA
    if _CONTACTO.search(dito):
        return CONTACTO
    return DESPEDIDA if so_se_despediu(texto) else None


def pede_os_dados(estado: Mapping[str, Any]) -> bool:
    """De quem fala de pagar: se quer saber como e para onde (KAM-681), e nao ate quando, porque falhou ou que nao paga."""
    return not _SEM_PEDIR_OS_DADOS.search(" ".join(sem_acento_minusculo(_texto_do_turno(estado)).split()))


def fala_de_um_meio(estado: Mapping[str, Any]) -> bool:
    """Se pergunta por onde pode pagar («aceitam multicaixa?»), e nao pelos dados do pedido que ja tem."""
    return _DIZ_O_MEIO.search(sem_acento_minusculo(_texto_do_turno(estado))) is not None


def decidido(estado: Mapping[str, Any]) -> str | None:
    """O assunto com que o `classify` ficou neste turno, venha das regras ou do modelo."""
    return (estado.get("escolha_do_turno") or {}).get("assunto")


#: KAM-669. «não posso ir aí, levam?»: **a mensagem toda**. «não posso sair de casa» fica de fora, porque pode ser quem o nao deixam.
_PEDE_QUE_LEVEM: Final = re.compile(
    r"^[\s.,;:!?…-]*(?:(?:ola|bom dia|boa tarde|boa noite)[\s.,;:!?…-]+)?(?:eu )?nao (?:posso|consigo) (?:ir|passar) (?:ai|a loja|a vossa loja)[\s.,;:!?…-]+"
    r"(?:voces )?(?:levam|entregam|trazem|fazem entregas?)(?: (?:ca|em casa|ate ca|a casa|ao domicilio))?[\s.,;:!?…-]*$"
)


def so_pede_que_levem(texto: str) -> bool:
    return _PEDE_QUE_LEVEM.match(" ".join(sem_acento_minusculo(texto).split())) is not None


#: KAM-678, decisao do fundador. **A mensagem toda**, e so com «quero»: «preciso» e «queria falar com
#: alguem» tambem os diz quem nao esta a comprar, e continuam a perguntar-se.
_PEDE_UMA_PESSOA: Final = re.compile(
    r"^[\s.,;:!?…-]*(?:(?:ola|bom dia|boa tarde|boa noite)[\s.,;:!?…-]+)?(?:eu )?quero falar com"
    r" (?:alguem|uma pessoa|um colega)(?: da loja)?(?:[\s,]+por favor)?[\s.,;:!?…-]*$"
)


def so_pede_uma_pessoa(texto: str) -> bool:
    """A mensagem toda, ou cada uma das do turno: quem nao teve resposta repete."""
    linhas = [" ".join(linha.split()) for linha in sem_acento_minusculo(texto).split("\n") if linha.strip()]
    return _PEDE_UMA_PESSOA.match(" ".join(linhas)) is not None or (bool(linhas) and all(map(_PEDE_UMA_PESSOA.match, linhas)))


def acerta_as_contas(estado: Mapping[str, Any], texto: str | None = None) -> bool:
    """Se quem tem uma encomenda por pagar escreveu so que quer acertar as contas.

    A guarda passa o `texto` que ela julga, com **todas** as mensagens do turno: o `_texto_do_turno` larga as que um
    recomeco anula, e entre elas podia ir a ameaca.
    """
    texto = _texto_do_turno(estado) if texto is None else texto
    return estado.get("stage") == "awaiting_payment" and bool(
        _ACERTA_AS_CONTAS.match(" ".join(sem_acento_minusculo(texto).split()))
    )


def assunto_do_turno(estado: Mapping[str, Any]) -> str | None:
    """O `assunto` do que se escreveu neste turno. Num lote, o de cada mensagem, e a despedida so se for tudo."""
    if acerta_as_contas(estado):
        return PAGAR
    linhas = [linha for linha in _texto_do_turno(estado).split("\n") if linha.strip()]
    ditos = [assunto(linha) for linha in linhas]
    uteis = [d for d in ditos if d != DESPEDIDA]
    if not uteis:
        return DESPEDIDA if ditos else None
    # «bom dia» ao lado de «quero devolver» nao muda de que se fala; «quero 2 camisas» muda.
    uteis = [d for d, linha in zip(ditos, linhas, strict=True) if d != DESPEDIDA and not e_saudacao(linha)]
    return uteis[0] if uteis and uteis[0] is not None and len(set(uteis)) == 1 else None


__all__ = [
    "COM_TEXTO",
    "fala_de_um_meio",
    "pede_os_dados",
    "CONTACTO",
    "CORRIGIR_DADOS",
    "DESCONTO",
    "DESPEDIDA",
    "DIA_DA_ENTREGA",
    "DO_MODELO",
    "MUDAR_A_ENTREGA",
    "PAGAR",
    "POS_VENDA",
    "TAXA",
    "acerta_as_contas",
    "agradeceu",
    "assunto",
    "assunto_do_turno",
    "decidido",
    "so_pede_que_levem",
    "so_pede_uma_pessoa",
    "so_se_despediu",
]
