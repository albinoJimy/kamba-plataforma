"""O nome, o numero e os outros dados do cliente, pedidos antes da encomenda (KAM-394).

So com `KAMBA_IDENTIFICACAO_DO_CLIENTE`. O `confirm_gate` pergunta ao COM que campos faltam e,
se faltar algum, a encomenda nao se cria: pergunta-se um de cada vez. No fim o carrinho volta
com o botao dele, porque so um toque encomenda.

## Os valores nao ficam na conversa

O `turno.py` tira da janela o que o `separar` le como resposta, antes de o grafo gravar a
entrada: fica a `MARCA_DOS_DADOS`, e o texto vai no `TEXTOS_POR_GUARDAR`. Nenhum no o escreve no
estado, nenhuma frase o repete, e nenhum modelo o ve.

## O que nao e resposta

«cancelar», «falar com um colega», «ver carrinho» ou outro artigo seguem o caminho deles, e a
pergunta fecha-se: o «Confirmar» volta a faze-la. A excepcao sao as observacoes, em que quase
tudo e resposta.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from ...dados_do_cliente import TEXTOS_POR_GUARDAR
from ...guardas import aprendido, regras
from ...privacidade.detector import PADRAO_DE_NIF
from ...privacidade.dicionarios import NOMES_PROPRIOS
from ...saida import (
    BOTAO_APAGAR_DADOS,
    BOTAO_ESTE_NUMERO,
    BOTAO_NAO_APAGAR_DADOS,
    BOTAO_OUTRO_NUMERO,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_SALTAR,
    PREFIXO_DOS_DADOS,
)
from ...tls.entrega import ENTREGA
from .apoio import (
    Dependencias,
    _avisos_com,
    _botao_do_turno,
    _mensagens_deste_turno,
    _ultima_resposta,
)
from .arestas import DADOS_COMPLETOS, DADOS_EM_FALTA, DADOS_INDISPONIVEIS
from .carrinho import _o_carrinho_outra_vez
from .frases_do_carrinho import _NADA_A_ALTERAR
from .escolha import _so_fala_do_artigo
from .guardado import pede_o_carrinho
from .leitura import (
    _CORTESIA,
    e_saudacao,
    intencao_por_regras,
    largou_o_carrinho,
    nao_quer_cancelar,
    pede_o_menu,
    pediu_cancelamento,
    pergunta_o_que_vende,
    pergunta_por_quem_responde,
    quer_cancelar,
    quer_voltar,
    recua,
    sem_acento_minusculo,
)
from .leitura_da_entrega import MORADA, e_de_morada, ler as ler_da_entrega
from .linhas import carrinho_vivo
from .perguntas import perguntar
from .quantidade import ler_quantidade, nucleo_do_nome, palavras_soltas
from .textos import BOTAO_CANCELAR, BOTAO_HUMANO, TEXTOS_DA_REVISAO, TEXTOS_DOS_DADOS

#: Os passos. Sao os campos do COM, menos o `outro_numero`, que tambem se guarda no `numero`.
OUTRO_NUMERO: Final = "outro_numero"
#: Os que o cliente pode saltar, por toque ou por escrito.
SALTAM_SE: Final = ("segundo_contacto", "email", "observacoes")

#: Durante quanto tempo o que o cliente escreve ainda responde a pergunta. *Proposta*. Passada
#: uma hora, um «Camisa azul» e um artigo, e nao um nome.
PRAZO_DA_PERGUNTA_S: Final = 3_600
#: Depois dela, ou com o cliente ja noutro assunto, so conta o que nao pode ser outra coisa: um nome
#: conhecido, um NIF, um email, um telefone. *Proposta*, a janela da Meta.
PRAZO_DO_INEQUIVOCO_S: Final = 86_400

#: As intencoes que nao largam a pergunta: respondem-se, e o cliente volta a ela.
_NAO_FECHAM: Final = ("info_loja", "encomenda", "pagamento_estado")

#: As do cliente que quer outra coisa, em vez de dizer o nome ou o numero.
_OUTRA_COISA: Final = ("humano", "info_loja", "comprar", "preco_stock", "encomenda", "pagamento_estado", "produto")

_APRESENTA_SE: Final = re.compile(
    r"^\W*(?:(?:ola|oi|bom dia|boa tarde|boa noite|sim)\W+)?"
    r"(?:(?:eu )?(?:chamo-me|me chamo|chamo me)|(?:o )?meu nome (?:completo )?(?:e|:)|nome(?: completo)?\s*:|(?:eu )?sou (?:o|a)|e (?:o|a)(?=[^?]*$))\s+"
)
#: Quem nao quer dizer. **Antes do cancelamento**: «não quero dar o nome» nao larga o carrinho.
_RECUSA: Final = re.compile(
    r"^\W*(?:nao|nao (?:digo|dou|tenho|sei|uso|e preciso|precisa(?:m)?|interessa)(?:\W.*)?|"
    r"(?:prefiro|preferia) nao(?:\W.*)?|sem nome|nao me apetece|nao (?:quero|queria)|"
    r"nao (?:quero|queria|vou|posso|gosto de|pretendo) (?:lhe |vos )?"
    r"(?:dar|dizer|partilhar|fornecer|mostrar|escrever|informar|por|deixar|identificar)\b.*)\W*$",
    re.DOTALL,
)
_SALTA: Final = re.compile(
    r"^\W*(?:nao|nada|nenhum[a]?|sem|salt\w+|passar?|avancar?|seguinte|nao (?:tenho|ha|quero|preciso|uso)"
    r"(?: (?:nada|nenhum[a]?|outro|email|mais|observac\w+|a acrescentar|a dizer|dar|dizer))*|"
    r"sem (?:observac\w+|email)|(?:e )?(?:so|tudo)(?: isso)?)"
    r"(?:\W+(?:obrigad[oa]|por favor|pfv))*\W*$"
)
#: A resposta escrita a «pode contactá-lo neste número?»: so palavras destas, e uma das que decidem.
_DO_SIM: Final = frozenset(
    "sim ok okay claro certo certeza este esse mesmo pode confirmo confirmar serve bem isso exacto perfeito".split()
)
_A_VOLTA_DO_NUMERO: Final = _DO_SIM | frozenset(
    "nao outro um o e ser usa usar usem use podem quero prefiro tenho numero whatsapp do no por favor pfv "
    "obrigado obrigada proprio aqui esta que com meu".split()
)

_LETRA: Final = re.compile(r"[^\W\d_]")
#: O que ninguem se chama, e que um cliente escreve a meio. So a mensagem inteira.
_NAO_E_NOME: Final = frozenset(
    "sim ok okay claro certo confirmo confirmar confirma pode ser este esse mesmo outro numero telefone "
    "whatsapp nome qual quem como porque isso nada continuar seguinte feito pronto esta bem obrigado "
    "obrigada por favor meu minha o a e de do da eu aqui email saltar tudo ja entao".split()
)
#: Como comeca uma frase que nao e um nome: uma pergunta, um pedido, um adiamento.
_COMECA_UMA_FRASE: Final = frozenset(
    "quem como porque para quando onde qual quais que quanto quantos quanta quantas agora depois antes mais "
    "espera espere esperem aguarda aguarde calma apaga apague apaguem quero queria preciso precisa posso pode "
    "podem podes vou vais vai tem tens ha ajuda ajude ajudem manda mande mandem volta voltar ver vem fala falar "
    "diz diga digam ja nao nem so sem com se eu tu voce voces isto isso esse essa este esta o a os as um uma "
    "meu minha e é parar para sair boa bom muito muita obrigado obrigada desculpa desculpe desisto deixa "
    "quanto custa compra comprar entrega entregar paguei pagar".split()
)
#: KAM-673. As palavras com que se fala do pedido. Uma delas numa resposta a «Como se chama?» diz que a frase e sobre o
#: carrinho que esta a vista, e nao um nome: «TIRA A CAMISA», «põe mais uma», «confirmar encomenda», «em dinheiro».
#: Inteiras, e nao pelo principio: «Mandela» e «Mandume» sao pessoas.
_DO_PEDIDO: Final = frozenset(
    "carrinho pedido encomenda compra compras artigo artigos produto produtos unidade unidades quantidade tamanho cor "
    "total preco precos taxa valor desconto promocao conta factura fatura recibo loja catalogo menu "
    "entrega entregas entregar entregue entregam entregas envio enviar enviam domicilio levantar levantamento levanto "
    "buscar receber recebo morada bairro zona endereco casa chega chegam "
    "dinheiro numerario multicaixa transferencia transferir iban cartao referencia pagamento "
    "finalizar finaliza concluir conclui avancar avanca prosseguir prossegue terminar fechar "
    "tambem mais menos outro outra outros outras afinal tudo "
    "camisa camisas sapato sapatos azul azuis preto preta amarelo amarela vermelho vermelha cinzento cinzenta roxo roxa".split()
)
#: Os verbos de mexer no carrinho, inteiros.
_MEXE: Final = re.compile(
    r"\b(?:tir|retir|junt|acrescent|adicion|alter|mud|troc|coloc|bot|aument|diminu|reduz|elimin|apag)(?:a|e|o|ar|ir|em|i|am)\b"
    r"|\b(?:remov|met)(?:e|a|er|o)\b|\b(?:enganei|engano)\b|\b(?:poe|ponha|troque|coloque|corrige|corrija|corrigir|reduzir|diminui)\b"
)
#: Quem so acusa a recepcao, ou carrega no que ainda nao esta la: diz-se o que falta, e nao que escreveu mal.
_SO_ACUSA: Final = re.compile(
    r"^\W*(?:(?:sim|ok|okay|certo|claro|esta bem|bem|pode ser|combinado|obrigad[oa]|confirm(?:o|ar|a|ado)|quero|ja|entao|pode|por favor|pagar)\b\W*)+$"
)
#: Diz o nome com todas as letras: o que vem a seguir e ele, seja o que for.
_DIZ_O_NOME: Final = re.compile(r"\b(?:chamo-me|me chamo|chamo me|nome)\b")
#: Palavras de ligacao de um nome: um pedaco que comece por uma continua o de antes.
_LIGA_O_NOME: Final = ("da", "de", "do", "das", "dos", "e")
#: O que se cola a seguir a apresentacao: «chamo-me Ana e quero saber o preço».
_ACABA_O_NOME: Final = re.compile(r"[,;.!?\n]|\s(?:e (?:quero|queria|preciso|gostava|tenho|vou)|mas|quero|queria)\b")
_DUVIDA: Final = re.compile(
    r"[a-z]\W*\?|^\W*(?:(?:e |mas )?(?:para que|por ?que|quem|o que|como assim|e (?:seguro|obrigatorio|preciso|mesmo preciso)))\b"
)
#: Um telefone: nove algarismos de Angola, com ou sem o indicativo, ou um de fora com o `+` ou o
#: `00`. Dez algarismos soltos sao um NIF. A regra do `contrato.ts` do COM.
_TELEFONE: Final = re.compile(r"(?:(?:\+|00)?244)?[29]\d{8}|(?:\+|00)[1-9]\d{8,14}")
_ALGARISMOS: Final = re.compile(r"\+?\d[\d\s().-]*\d")
_EMAIL: Final = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
#: O tecto das palavras de um nome. *Proposta*. Acima dele e uma frase, a nao ser que comece por um
#: nome proprio conhecido, ou que todas as palavras levem maiuscula; e esse tem tambem um tecto.
_PALAVRAS_DO_NOME: Final = 7
_PALAVRAS_DE_UM_NOME_COMPRIDO: Final = 14

#: «apaguem os meus dados», «quero eliminar as minhas informações», «apaga o meu número».
_PEDE_APAGAR: Final = re.compile(
    r"\b(?<!nao )(?:apag|elimin|remov|exclu|delet|esquec)\w*(?:[- ](?:me|se))?(?: (?:ja|todos?|todas?))*"
    r" (?:(?:os|as|o|a|de) )?(?:todos? os |todas? as )?(?:meus?|minhas?) "
    r"(?:dados?|informac\w+|nome|numero|telefone|contactos?|email|nif|registos?|conversas?)\b"
)
#: Os dados da pessoa, e nao os de uma entrega ou de uma conta para pagar.
_OS_MEUS_DADOS: Final = (
    r"(?:todos? |todas? )?(?:(?:os|as|a) )?(?:meus|minhas?) (?:dados|informac(?:oes|ao))(?: pessoais)?\b"
    r"(?! (?:(?:de|da|do|dos|das|para) )?(?:a |o )?(?:entrega|envio|pagamento|encomenda|pedido|factur\w*|banc\w*|conta)\b)"
)
_SOBRE_MIM: Final = r"(?:sobre|de|acerca de) mim\b"
_QUEM_TEM: Final = r"(?:(?:voces|a loja|esta loja) )?"
#: KAM-576: «quero uma cópia dos meus dados», «que dados têm sobre mim?», «mandem-me os meus dados». Uma oracao de cada vez.
_PEDE_A_COPIA: Final = re.compile(
    rf"\bcopia (?:de |d)?{_OS_MEUS_DADOS}"
    rf"|\bcopia (?:de |d)(?:todos |todas )?(?:os |as |a )?(?:dados|informac\w+)\b[^,.;!?]{{0,40}}\b{_SOBRE_MIM}"
    r"|\b(?:que|quais(?: sao)?(?: os| as)?|(?:ver|saber|receber|consultar) (?:os|as)) (?:dados|informac(?:oes|ao)) (?:pessoais )?(?:e )?(?:que )?"
    rf"{_QUEM_TEM}(?:tem|teem|guardam?|sabem?) {_QUEM_TEM}(?:guardad\w+ )?{_SOBRE_MIM}"
    rf"|\bo que (?:e que )?{_QUEM_TEM}(?:tem|teem|guardam?|sabem?) {_QUEM_TEM}(?:guardado )?(?:sobre|acerca de) mim\b"
    rf"|\b(?:ver|consultar|receber|descarregar|baixar|exportar|aceder a|acesso a|download d)(?:o?s)? {_OS_MEUS_DADOS}"
    rf"|\b(?:mand|envi|mostr|pass|d)(?:a|e|em|ar|eem)[- ]me {_OS_MEUS_DADOS}"
    rf"|\b(?:mandem?|enviem?|mostr(?:a|em?)) {_OS_MEUS_DADOS}"
    rf"|\b(?:quero|queria) {_OS_MEUS_DADOS}(?=(?:\W+(?:por favor|pfv|obrigad[oa]))*\W*$)"
)
#: O principio da oracao que pede a copia, ate onde o `_PEDE_A_COPIA` comeca.
_ABRE_O_PEDIDO: Final = re.compile(
    r"\b(?:quero|queria|gostava|gostaria|preciso|desejo)(?: (?:de|que|me|saber|ver|ter|receber|pedir|uma?|a))*\s*$"
)
_JUNTA_OUTRA_COISA: Final = re.compile(r"\b(?:e|mais|tambem)\b|[,;\n]")
#: Quem nega, quem ja mandou os dele, e quem fala do acesso de outra pessoa.
_NAO_PEDE_A_COPIA: Final = re.compile(
    r"\b(?:nao|nunca|sem|mandei|enviei|entreguei|anexei|tenham?|tem acesso|teem acesso|tiver(?:em)?|(?:da|dar|dao|deem) acesso)\b"
)
_SIM: Final = re.compile(r"^\W*(?:sim|ok|quero|pode|podem|claro|apag\w+|confirmo)(?:\W+(?:quero|pode|podem|apagar|apaguem|tudo|os dados|por favor|pfv|obrigad[oa]))*\W*$")
_NAO: Final = re.compile(r"^\W*(?:nao|deixa(?: estar)?|esquece)(?:\W+(?:quero|apagar|apaguem|apague|obrigad[oa]|e preciso|por favor))*\W*$")


#: As leituras que nao deram a resposta: a pergunta repete-se, cada uma com a frase dela.
_POR_RESPONDER: Final = ("invalido", "falta", "duvida")


@dataclass(frozen=True, slots=True)
class Lida:
    """O que uma mensagem respondeu. `valor` so vive neste turno.

    `tipo`: `dado`, `whatsapp`, `saltado`, `outro`, `invalido`, `falta` (so acusou a recepcao), `duvida` ou `recusa`.
    """

    tipo: str
    campo: str
    valor: str | None = None


# ---------------------------------------------------------------- a leitura


def pede_apagar(texto: str) -> bool:
    """Se o cliente pediu, com todas as letras, para apagar os dados dele."""
    return bool(_PEDE_APAGAR.search(sem_acento_minusculo(texto)))


def _onde_pede_a_copia(texto: str) -> tuple[int, int] | None:
    """O bocado em que se pede a copia. A recusa so conta na mesma oracao, e antes dele."""
    for oracao in re.finditer(r"(?:(?! mas )[^,.;!?\n])+\??", sem_acento_minusculo(texto)):
        achado = _PEDE_A_COPIA.search(oracao.group())
        if achado is not None and not _NAO_PEDE_A_COPIA.search(oracao.group()[: achado.end()]):
            return oracao.start() + achado.start(), oracao.start() + achado.end()
    return None


def _da_a_copia(deps: Dependencias) -> bool:
    return deps.dados_do_cliente is not None and deps.dados_do_cliente.com_copia


def pede_a_copia(deps: Dependencias, texto: str) -> bool:
    """Se o cliente pediu a copia dos dados dele, e ha quem a de."""
    return _da_a_copia(deps) and _onde_pede_a_copia(texto) is not None


def _pede_mais_do_que_a_copia(texto: str) -> bool:
    """«quero duas camisas e quero ver os meus dados»: o resto da mensagem tambem pede resposta."""
    onde = _onde_pede_a_copia(texto)
    if onde is None:
        return not _so_cortesia(texto)
    dito = sem_acento_minusculo(texto)
    antes, depois = dito[: onde[0]], dito[onde[1] :]
    if _so_cortesia(depois) or not _JUNTA_OUTRA_COISA.search(depois):
        # KAM-638. O «quero uma» de «quero uma copia dos meus dados» e o do pedido, e nao o de uma
        # compra. Com «e uma camisa azul» a seguir serve aos dois, e fica.
        antes = _ABRE_O_PEDIDO.sub(" ", antes)
    return intencao_por_regras(f"{antes} {depois}") in _OUTRA_COISA


def _e_uma_ordem(texto: str) -> bool:
    """O que manda sempre, mesmo a meio das observacoes."""
    return (
        quer_cancelar(texto)
        or largou_o_carrinho(texto)
        or nao_quer_cancelar(texto)
        or pede_apagar(texto)
        or _onde_pede_a_copia(texto) is not None
        or intencao_por_regras(texto) == "humano"
        or bool(re.match(r"^\W*(?:ver|mostrar?) (?:o )?(?:meu )?carrinho\W*$", sem_acento_minusculo(texto)))
    )


def _quer_outra_coisa(texto: str) -> bool:
    return (
        _e_uma_ordem(texto)
        or pediu_cancelamento(texto)
        or pede_o_carrinho(texto)
        or intencao_por_regras(texto) in _OUTRA_COISA
    )


def _nome(texto: str) -> tuple[str | None, bool]:
    """`(nome, inequivoco)`. O COM volta a conferi-lo, e e ele que decide."""
    limpo = re.sub(r"\s+", " ", texto).strip(" .,!;:\n\t")
    # Os acentos tiram-se letra a letra, e as posicoes sao as mesmas.
    achado = _APRESENTA_SE.match(sem_acento_minusculo(limpo))
    if achado is not None:
        limpo = limpo[achado.end() :].strip(" .,!;:")
        if (fim := _ACABA_O_NOME.search(sem_acento_minusculo(limpo))) is not None:
            limpo = limpo[: fim.start()].strip()
    palavras = re.findall(r"[a-z]+", sem_acento_minusculo(limpo))
    serve = (
        len(_LETRA.findall(limpo)) >= 2
        and not re.search(r"[\d@/?]", limpo)
        and not all(p in _NAO_E_NOME for p in palavras)
        and palavras[0] not in _COMECA_UMA_FRASE
    )
    if not serve:
        return None, False
    if achado is not None:
        return limpo, len(palavras) <= _PALAVRAS_DE_UM_NOME_COMPRIDO
    fortes = [p for p in limpo.split() if sem_acento_minusculo(p) not in _LIGA_O_NOME]
    inequivoco = 2 <= len(palavras) <= _PALAVRAS_DE_UM_NOME_COMPRIDO and (
        palavras[0] in NOMES_PROPRIOS or (len(fortes) > 1 and all(p[0].isupper() for p in fortes))
    )
    return (limpo if inequivoco or len(palavras) <= _PALAVRAS_DO_NOME else None), inequivoco


def _conhecido(nome: str) -> bool:
    """Um nome de duas palavras ou mais, a comecar por um nome proprio da lista."""
    palavras = re.findall(r"[a-z]+", sem_acento_minusculo(nome))
    return len(palavras) > 1 and palavras[0] in NOMES_PROPRIOS


def _que_numero(dito: str) -> str | None:
    """`whatsapp`, `outro` ou `None`, do que se escreveu em vez de tocar."""
    palavras = set(re.findall(r"[a-z]+", dito))
    if not palavras or palavras - _A_VOLTA_DO_NUMERO or re.search(r"[\d?]", dito):
        return None
    if palavras & {"outro", "nao"}:
        return "outro"
    return "whatsapp" if palavras & _DO_SIM else None


def _telefone(texto: str) -> str | None:
    """O unico numero de telefone da frase: «o meu número é 923 111 222»."""
    achados = _ALGARISMOS.findall(texto)
    if len(achados) != 1 or not _TELEFONE.fullmatch(re.sub(r"[\s().-]", "", achados[0])):
        return None
    return str(achados[0])


def _mal_dito(texto: str, campo: str) -> Lida:
    return Lida("duvida" if _DUVIDA.search(sem_acento_minusculo(texto)) else "invalido", campo)


def _mexe_no_pedido(texto: str, *, pede_algarismos: bool = False) -> bool:
    """KAM-673. Com o carrinho a vista, «tira a camisa», «alterar», «são 3» e «levantar» sao sobre ele.

    Com `pede_algarismos`, um «12» e um telefone ou um NIF a meio, e nao doze unidades.
    """
    dito = sem_acento_minusculo(texto)
    palavras = re.findall(r"[a-z]+", dito)
    if palavras[:1] and palavras[0] in NOMES_PROPRIOS and len(palavras) > 1 or _DIZ_O_NOME.search(dito):
        return False  # «Domingos Preço» e «chamo-me Conta» sao pessoas
    return bool(_MEXE.search(dito)) or bool(_DO_PEDIDO & set(palavras)) or (
        _so_um_numero(texto) and not (pede_algarismos and re.search(r"\d{2}", texto))
    )


def _so_um_numero(texto: str) -> bool:
    """«3», «são 3»: a quantidade, e nao o que se perguntou."""
    return _so_fala_do_artigo(sem_acento_minusculo(texto), "") and ler_quantidade(texto, "", resposta=True).valor is not None


def _ler_nome(texto: str) -> Lida | None:
    nome, inequivoco = _nome(texto)
    do_pedido = _mexe_no_pedido(texto)
    # Antes dos assuntos: «Domingos Preço» e «Osvaldo Remédio» sao pessoas.
    if nome is not None and inequivoco and not do_pedido:
        return Lida("dado", "nome", nome)
    if _RECUSA.match(sem_acento_minusculo(texto)):
        return Lida("recusa", "nome")
    if _SO_ACUSA.match(sem_acento_minusculo(texto)) or e_saudacao(texto):
        return Lida("falta", "nome")
    if not _segue(texto) or _quer_outra_coisa(texto) or do_pedido:
        return None
    if nome is None:
        # Uma frase comprida e outra conversa, e o modelo que a leia.
        return None if len(texto.split()) > _PALAVRAS_DO_NOME else _mal_dito(texto, "nome")
    return Lida("dado", "nome", nome)


def _ler_numero(texto: str, passo: str) -> Lida | None:
    dito = sem_acento_minusculo(texto)
    if (telefone := _telefone(texto)) is not None and not _quer_outra_coisa(texto):
        return Lida("dado", "numero", telefone)
    qual = _que_numero(dito)
    if passo == "numero" and qual is not None:
        return Lida(qual, "numero")
    if passo == OUTRO_NUMERO:
        if _RECUSA.match(dito):
            return Lida("recusa", "numero")
        if qual == "whatsapp" and {"este", "esse", "mesmo", "whatsapp"} & set(dito.split()):
            return Lida(qual, "numero")
    # Quem corrige o nome a seguir: «Ana», e logo depois «Ana Maria da Costa». So o que e mesmo um nome.
    do_pedido = _mexe_no_pedido(texto, pede_algarismos=True)
    nome, inequivoco = _nome(texto)
    if nome is not None and inequivoco and not do_pedido:
        return Lida("dado", "nome", nome)
    if _SO_ACUSA.match(dito):
        return Lida("falta", "numero")
    return None if _quer_outra_coisa(texto) or do_pedido else _mal_dito(texto, "numero")


def _segue(texto: str) -> bool:
    """`False` no que as guardas travam: segue o caminho delas."""
    return regras.veredicto_por_regras(texto) in (None, "ok")


def _inequivoca(passo: str, texto: str) -> Lida | None:
    """A resposta que so pode ser a esta pergunta, chegue quando chegar."""
    lida = ler_resposta(passo, texto) if passo != "observacoes" else None
    if lida is None or lida.tipo != "dado" or lida.valor is None:
        return None
    if lida.campo != "nome" or _conhecido(lida.valor) or _APRESENTA_SE.match(sem_acento_minusculo(texto)):
        return lida
    return None


def ler_resposta(passo: str, texto: str) -> Lida | None:
    """O que o texto responde a pergunta do `passo`, ou `None` se fala de outra coisa."""
    if not texto.strip():
        return None
    if pede_o_menu(texto) or pergunta_o_que_vende(texto) or pergunta_por_quem_responde(texto):
        return None  # KAM-587: abre-se o menu, e ninguem fica a chamar-se assim
    if recua(texto):
        return None  # KAM-671: volta o carrinho, com a mesma pergunta
    if quer_voltar(texto):
        return _mal_dito(texto, "numero" if passo == OUTRO_NUMERO else passo)  # a pergunta repete-se
    dito = sem_acento_minusculo(texto)
    if passo == "nome":
        return _ler_nome(texto)
    if passo == "nif":
        # Antes das guardas: o NIF de uma pessoa tem a forma do numero do bilhete dela.
        juntos = re.sub(r"(?<=[0-9a-z])[ .-](?=[0-9])|(?<=[0-9])[ .-](?=[a-z]{2}[ .-]?[0-9]{3}\b)", "", dito)
        achados = [a.group() for a in PADRAO_DE_NIF.finditer(juntos)] or [
            a.group() for a in PADRAO_DE_NIF.finditer(dito)
        ]
        if len(achados) == 1:
            return Lida("dado", "nif", achados[0])
    if not _segue(texto):
        return None
    if passo in ("numero", OUTRO_NUMERO):
        return _ler_numero(texto, passo)
    if passo == "nif":
        if _RECUSA.match(dito):
            return Lida("recusa", "nif")
        return None if _quer_outra_coisa(texto) or _mexe_no_pedido(texto, pede_algarismos=True) else _mal_dito(texto, "nif")
    if passo in SALTAM_SE:
        if _SALTA.match(dito):
            return Lida("saltado", passo)
        if passo == "observacoes":
            # «tira a camisa» e «3» mudam o pedido. O resto e da loja, e uma compra escrita aqui diz-se (`a_rever`).
            muda = _MEXE.match(dito) is not None or _so_um_numero(texto)
            return None if _e_uma_ordem(texto) or muda else Lida("dado", passo, texto)
        if passo == "email" and (achado := _EMAIL.search(texto)):
            return Lida("dado", passo, achado.group().strip(".,;"))
        if passo == "segundo_contacto" and (telefone := _telefone(texto)) is not None:
            return Lida("dado", passo, telefone)
        return None if _quer_outra_coisa(texto) or _mexe_no_pedido(texto, pede_algarismos=True) else _mal_dito(texto, passo)
    return None


# ------------------------------------------------------- a pergunta em aberto


def _aberta(estado: Mapping[str, Any], turn_id: Any, agora: float) -> Mapping[str, Any] | None:
    """A pergunta a que este turno responde. A de antes, se o turno se repete.

    `so_inequivoco` diz que ja venceu, ou que o cliente mudou de assunto.
    """
    pergunta = estado.get("identificacao") or {}
    repetido = pergunta.get("mudado_em") == turn_id
    if repetido or pergunta.get("largada"):
        pergunta = dict(pergunta.get("antes") or {}, largada=not repetido)
    if not pergunta.get("passo"):
        return None
    ha = agora - float(pergunta.get("em") or 0)
    if ha > PRAZO_DO_INEQUIVOCO_S:
        return None
    carrinho = estado.get("cart")
    escolha = (carrinho.get("entrega") if isinstance(carrinho, Mapping) else None) or {}
    return dict(
        pergunta,
        so_inequivoco=ha > PRAZO_DA_PERGUNTA_S or bool(pergunta.get("largada")),
        a_entregar=escolha.get("modo") == ENTREGA,
        artigos=_artigos_do(carrinho),
    )


def _artigos_do(carrinho: Any) -> frozenset[str]:
    """As palavras dos nomes dos artigos que o cliente tem a frente."""
    ofertas = (carrinho.get("ofertas") if isinstance(carrinho, Mapping) else None) or ()
    return frozenset().union(*(nucleo_do_nome(str(o.get("nome") or "")) for o in ofertas))


def passo_aberto(estado: Mapping[str, Any], agora: float) -> str | None:
    """O dado que se perguntou e ainda se espera, ou `None`. Uma pergunta largada ou vencida ja nao espera."""
    pergunta = estado.get("identificacao") or {}
    # Uma pergunta largada ja perdeu o `passo` (`_fechada`).
    return pergunta.get("passo") if agora - float(pergunta.get("em") or 0) <= PRAZO_DA_PERGUNTA_S else None


def _ler(aberta: Mapping[str, Any], texto: str) -> Lida | None:
    if (
        aberta.get("mudar")
        and not aberta["so_inequivoco"]
        and _NADA_A_ALTERAR.match(sem_acento_minusculo(texto))
    ):
        return Lida("recusa", aberta["passo"])
    if aberta["passo"] == "nome" and aberta["a_entregar"] and (e_de_morada(texto) or _lote_e_quadra(texto)):
        # KAM-395: «portão azul» a seguir a pergunta do nome ainda e a morada. «João da Praça» e uma pessoa.
        diz_o_nome = _DIZ_O_NOME.search(sem_acento_minusculo(texto)) is not None
        if not diz_o_nome and ("," in texto or not _conhecido(texto)):
            return None
    if aberta["passo"] == "nome" and aberta["artigos"] & set(palavras_soltas(texto)):
        # KAM-673: «e o perfume rosa», com um no carrinho. «Rosa» e «Rosa Camisa» continuam a ser pessoas.
        dito = sem_acento_minusculo(texto)
        if not _DIZ_O_NOME.search(dito) and (re.findall(r"[a-z]+", dito) or [""])[0] not in NOMES_PROPRIOS:
            return None
    return (_inequivoca if aberta["so_inequivoco"] else ler_resposta)(aberta["passo"], texto)


def _lote_e_quadra(texto: str) -> bool:
    """KAM-673. «Quadra 5 lote 12»: nenhum nome leva algarismos. Um telefone e a resposta seguinte."""
    return bool(re.search(r"\d", texto)) and not re.search(r"\d{9}", re.sub(r"[\s.-]", "", texto)) and ler_da_entrega(texto).tipo == MORADA


def separar(
    guardado: Mapping[str, Any], turn_id: str, textos: Sequence[str], agora: float
) -> tuple[bool, ...]:
    """Quais dos textos de um lote sao dados do cliente. O `turno.py` tira-os da janela.

    `guardado` sao os valores do *checkpoint*, antes de o turno correr.

    shortcut: so le o texto escrito, e o `stt.texto` de um audio nao passa por aqui; revê-se quando se
    ligar a transcricao de voz.
    """
    aberta = _aberta(guardado, turn_id, agora)
    if aberta is None:
        return (False,) * len(textos)
    # KAM-607: «ele esta aqui e tenho medo» nao e um nome. Fica na janela, e a guarda le-a.
    return tuple(_ler(aberta, t) is not None and not aprendido.perigo_a_vista(t) for t in textos)


def _respostas(deps: Dependencias, estado: Mapping[str, Any]) -> list[Lida]:
    aberta = _aberta(estado, estado["turn_id"], deps.relogio())
    por_guardar = TEXTOS_POR_GUARDAR.get()
    if aberta is None or not por_guardar:
        return []
    ordem = [i for i in estado.get("mensagens_do_turno") or () if i in por_guardar]
    return [lida for i in ordem if (lida := _ler(aberta, por_guardar[i])) is not None]


def so_dados(estado: Mapping[str, Any]) -> bool:
    """Se tudo o que o cliente escreveu neste turno ja saiu da janela."""
    do_turno = estado.get("mensagens_do_turno") or ()
    por_guardar = TEXTOS_POR_GUARDAR.get()
    return bool(do_turno) and all(i in por_guardar for i in do_turno)


def fala_dos_dados(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se o texto e nosso, diga o modelo de guarda o que disser."""
    return deps.dados_do_cliente is not None and (
        pede_apagar(texto) or pede_a_copia(deps, texto) or _responde_ao_apagar(estado, texto) is not None
    )


def _responde_ao_apagar(estado: Mapping[str, Any], texto: str) -> bool | None:
    """`True` ou `False` escritos logo a seguir a nossa pergunta; `None` se nao e resposta."""
    if not _ultima_resposta(estado).rstrip().endswith(TEXTOS_DOS_DADOS["apagar"]):
        return None
    dito = sem_acento_minusculo(texto)
    return True if _SIM.match(dito) else False if _NAO.match(dito) else None


# ------------------------------------------------------------- o `classify`


async def no_classify(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta de um turno sobre os dados do cliente, ou `None`. Sem modelo, e tambem degradado."""
    if deps.dados_do_cliente is None:
        return None
    feito = estado.get("identificacao") or {}
    if feito.get("mudado_em") == estado["turn_id"] and feito.get("apagou"):
        # O mesmo turno outra vez: a primeira resposta pode nao ter saido.
        return {"intent": "outro", "apagar_dados": feito["apagou"]}
    botao = _botao_do_turno(estado)
    if botao in (BOTAO_APAGAR_DADOS, BOTAO_NAO_APAGAR_DADOS):
        return await _apagar(deps, estado, botao == BOTAO_APAGAR_DADOS)
    if botao.startswith(PREFIXO_DOS_DADOS):
        return {"intent": "confirmar"}
    if botao:
        return None
    textos = [] if so_dados(estado) else _mensagens_deste_turno(estado)
    respostas = _respostas(deps, estado)
    if respostas and all(r.tipo == "recusa" for r in respostas) and (
        volta := _voltar_ao_carrinho(deps, estado)
    ):
        return volta
    if respostas and not any(_e_uma_ordem(t) for t in textos):
        return {"intent": "confirmar"}
    if estado.get("input_kind") not in ("text", "audio"):
        return None
    if any(pede_apagar(t) for t in textos):
        return {"intent": "outro", "apagar_dados": "perguntar", "identificacao": None}
    if any(pede_a_copia(deps, t) for t in textos):
        try:
            await _chamar(deps, estado, "copiar")
            return {"intent": "outro", "apagar_dados": "copia"}
        except Exception:  # noqa: BLE001 — a porta ja o registou, e diz-se ao cliente
            return {"intent": "outro", "apagar_dados": "por_copiar"}
    ditas = {r for t in textos if (r := _responde_ao_apagar(estado, t)) is not None}
    return await _apagar(deps, estado, ditas.pop()) if len(ditas) == 1 else None


def _voltar_ao_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """KAM-398. Quem afinal nao muda o nome vale pelo toque no «Ver o carrinho» da pergunta."""
    aberta = _aberta(estado, estado["turn_id"], deps.relogio())
    if aberta is None or not aberta.get("mudar"):
        return None
    return {
        **_abrir(aberta["mudar"]),
        "identificacao": {**_fechada(estado, aberta), "largada": True},
    }


def _abrir(cart_id: str) -> dict[str, Any]:
    return {"intent": "comprar", "botao": f"{PREFIXO_DE_ABRIR}{cart_id}", "input_kind": "interactive"}


def perguntar_outra_vez(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """KAM-673. Nao se percebeu, com o nome por dizer: volta o carrinho com a pergunta.

    So as opcoes dele deixavam-na por responder, e o nome escrito a seguir ja nao era lido.
    """
    vivo = carrinho_vivo(deps, estado)
    if vivo is None or passo_aberto(estado, deps.relogio()) is None:
        return None
    return _abrir(vivo["cart_id"])


async def _apagar(deps: Dependencias, estado: Mapping[str, Any], quer: bool) -> dict[str, Any]:
    desfecho = "fica"
    if quer:
        try:
            await _chamar(deps, estado, "apagar")
            desfecho = "apagados"
        except Exception:  # noqa: BLE001 — a porta ja o registou, e diz-se ao cliente
            desfecho = "por_apagar"
    return {
        "intent": "outro",
        "apagar_dados": desfecho,
        "identificacao": {"mudado_em": estado["turn_id"], "apagou": desfecho},
    }


def fora_do_assunto(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-673. Um «outro» do modelo nao e outro assunto: a pergunta fica aberta, e o nome a seguir ainda se le."""
    aberta = {} if passo_aberto(estado, deps.relogio()) is None else {"identificacao": estado["identificacao"]}
    return {"intent": "outro", **aberta}


def fechar_a_pergunta(estado: Mapping[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """O cliente mudou de assunto: o que escrever a seguir ja nao e o nome dele."""
    aberta = estado.get("identificacao") or {}
    if (
        not aberta.get("passo")
        or "identificacao" in delta
        or delta.get("intent") in (*_NAO_FECHAM, "confirmar")
    ):
        return delta
    return dict(delta, identificacao={**_fechada(estado, aberta), "largada": True})


def resposta_ao_apagar(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[str, tuple[str, ...]] | None:
    """`(texto, botoes)` do `safe_reply`, ou `None` se o turno nao falou disto."""
    desfecho = estado.get("apagar_dados")
    if desfecho is None:
        return None
    if desfecho == "perguntar":
        pergunta = TEXTOS_DOS_DADOS["apagar"]
        ditas = _mensagens_deste_turno(estado)
        if any(pede_a_copia(deps, t) for t in ditas):
            pergunta = f"{TEXTOS_DOS_DADOS['copia_antes']}\n{pergunta}"
        if any(not (pede_apagar(t) or pede_a_copia(deps, t) or _so_cortesia(t)) for t in ditas):
            pergunta = f"{TEXTOS_DOS_DADOS['outra_mensagem']}\n{pergunta}"
        return pergunta, (BOTAO_APAGAR_DADOS, BOTAO_NAO_APAGAR_DADOS)
    if desfecho == "copia" and any(_pede_mais_do_que_a_copia(t) for t in _mensagens_deste_turno(estado)):
        return f"{TEXTOS_DOS_DADOS['outra_mensagem']}\n{TEXTOS_DOS_DADOS['copia']}", ()
    return TEXTOS_DOS_DADOS[desfecho], (BOTAO_HUMANO,) if desfecho in ("por_apagar", "por_copiar") else ()


# --------------------------------------------------------- o `confirm_gate`


async def _chamar(deps: Dependencias, estado: Mapping[str, Any], accao: str, **campos: Any) -> Any:
    return await asyncio.to_thread(
        getattr(deps.dados_do_cliente, accao),
        tenant_id=estado["tenant_id"],
        contact_id=estado["contact_id"],
        turn_id=estado["turn_id"],
        **campos,
    )


async def largar_observacoes(deps: Dependencias, estado: Mapping[str, Any]) -> None:
    """O pedido que as observacoes acompanhavam largou-se. Se o COM nao responde, vencem sozinhas numa hora."""
    if deps.dados_do_cliente is None or not estado.get("identificacao"):
        return
    try:
        await _chamar(deps, estado, "largar_observacoes")
    except Exception:  # noqa: BLE001 — a porta ja o registou
        pass


def _do_toque(aberta: Mapping[str, Any], botao: str) -> Lida | None:
    """O toque vale enquanto a pergunta dele esta aberta; um antigo nao guarda nada."""
    passo = aberta["passo"]
    if passo in ("numero", OUTRO_NUMERO):
        if botao == BOTAO_ESTE_NUMERO:
            return Lida("whatsapp", "numero")
        if botao == BOTAO_OUTRO_NUMERO:
            return Lida("outro", "numero")
    if passo in SALTAM_SE and botao == f"{PREFIXO_DE_SALTAR}{passo}":
        return Lida("saltado", passo)
    return None


async def tratar(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `confirm_gate` num turno que responde a uma pergunta destas, ou `None`."""
    if deps.dados_do_cliente is None:
        return None
    aberta = _aberta(estado, estado["turn_id"], deps.relogio())
    if aberta is None:
        return None
    botao = _botao_do_turno(estado)
    if botao:
        toque = None if aberta.get("largada") else _do_toque(aberta, botao)
        respostas = [] if toque is None else [toque]
    else:
        respostas = _respostas(deps, estado)
    if not respostas:
        return None
    passo = aberta["passo"]
    # Vale a ultima resposta util: quem escreveu dois nomes seguidos corrigiu o primeiro.
    uteis = [r for r in respostas if r.tipo not in (*_POR_RESPONDER, "recusa")]
    lida = _junta(uteis) if uteis else respostas[-1]
    notas = _notas(estado, passo, respostas, lida)
    if lida.tipo == "recusa":
        deps.dados_do_cliente.avisar("recusa")
        return _pergunta(deps, estado, aberta, passo, "recusa", *notas)
    if lida.tipo in _POR_RESPONDER:
        return _pergunta(deps, estado, aberta, passo, lida.tipo, *notas)
    if lida.tipo == "outro":
        return _pergunta(deps, estado, aberta, OUTRO_NUMERO, None, *notas)
    try:
        guardado = await _chamar(
            deps, estado, "guardar", campo=lida.campo, resposta=lida.tipo, valor=lida.valor
        )
        falta = await _chamar(deps, estado, "falta") if guardado else ()
        if falta and (resto := _da_seguinte(estado, falta[0], respostas)) is not None:
            # «Ana Maria» e «923 111 222» no mesmo lote: o numero ja responde a pergunta que vinha a seguir.
            if await _chamar(deps, estado, "guardar", campo=resto.campo, resposta="dado", valor=resto.valor):
                falta = await _chamar(deps, estado, "falta")
                notas = tuple(n for n in notas if n != "outra_mensagem")
    except Exception:  # noqa: BLE001 — a porta ja o registou. Nao se avanca (criterio «Transitoria»)
        return _pergunta(deps, estado, aberta, passo, "falha", *notas)
    if not guardado:
        return _pergunta(deps, estado, aberta, passo, "invalido", *notas)
    acima = bool((estado.get("cart") or {}).get("acima_do_maximo"))
    if falta and not acima:
        return _pergunta(deps, estado, aberta, falta[0], None, *notas)
    # O carrinho pode ter passado da meia hora dele enquanto o cliente respondia. Volta na mesma:
    # e proposto outra vez, ao preco de agora, e mudar ou largar o carrinho fechava a pergunta. KAM-682: acima do valor
    # maximo volta ja, a dize-lo, e o que falta pergunta-se quando o pedido couber.
    carrinho = estado.get("cart")
    if isinstance(carrinho, Mapping):
        carrinho = dict(carrinho, expira_at=deps.relogio() + deps.ttl_do_carrinho_s)
    return {
        **await _o_carrinho_outra_vez(deps, dict(estado, cart=carrinho), *(() if acima else (DADOS_COMPLETOS,))),
        "identificacao": {**_fechada(estado, aberta), "notas": notas},
    }


def _junta(uteis: Sequence[Lida]) -> Lida:
    """A resposta de um lote. Os pedacos de um nome juntam-se; de dois nomes inteiros vale o ultimo."""
    ultima = uteis[-1]
    if ultima.tipo != "dado" or ultima.campo not in ("nome", "observacoes"):
        return ultima
    ditos = [r.valor or "" for r in uteis if r.campo == ultima.campo and r.tipo == "dado"]
    if ultima.campo == "observacoes":
        return Lida("dado", "observacoes", "; ".join(ditos))
    nome = ditos[0]
    for dito in ditos[1:]:
        palavras = dito.split()
        continua = sem_acento_minusculo(palavras[0]) in _LIGA_O_NOME or len(palavras) == 1
        nome = f"{nome} {dito}" if continua and dito not in nome.split() else dito
    return Lida("dado", "nome", nome)


def _da_seguinte(estado: Mapping[str, Any], campo: str, respostas: Sequence[Lida]) -> Lida | None:
    """O que o cliente ja respondeu, no mesmo lote, a pergunta que vinha a seguir."""
    if campo == "observacoes" or len(respostas) < 2:
        return None
    por_guardar = TEXTOS_POR_GUARDAR.get()
    lidas = [
        lida
        for i in estado.get("mensagens_do_turno") or ()
        if i in por_guardar and (lida := _inequivoca(campo, por_guardar[i])) is not None and lida.campo == campo
    ]
    return lidas[-1] if lidas else None


def _so_cortesia(texto: str) -> bool:
    return e_saudacao(texto) or bool(_CORTESIA.match(sem_acento_minusculo(texto)))


def _notas(
    estado: Mapping[str, Any], passo: str, respostas: Sequence[Lida], lida: Lida
) -> tuple[str, ...]:
    nomes = [r.valor for r in respostas if r.campo == "nome" and r.tipo == "dado"]
    trocou = lida.campo == "nome" and lida.tipo == "dado" and (
        passo != "nome" or any(n and n not in (lida.valor or "") for n in nomes)
    )
    # As outras mensagens do lote nao se perdem caladas (I1).
    ids = [i for i in estado.get("mensagens_do_turno") or () if i not in TEXTOS_POR_GUARDAR.get()]
    por_tratar = (
        bool(ids)
        and any(not _so_cortesia(t) for t in _mensagens_deste_turno(dict(estado, mensagens_do_turno=ids)))
    ) or (
        lida.tipo not in _POR_RESPONDER and any(r.tipo in ("invalido", "duvida") for r in respostas)
    )
    # Uma pergunta ou uma mudanca do pedido, escrita como observacao, guarda-se e diz-se.
    a_rever = lida.campo == "observacoes" and lida.tipo == "dado" and (
        "?" in (lida.valor or "") or intencao_por_regras(lida.valor or "") in ("comprar", "preco_stock", "info_loja")
    )
    return (
        *(("nome_trocado",) if trocou else ()),
        *(("observacoes_a_rever",) if a_rever else ()),
        *(("outra_mensagem",) if por_tratar else ()),
    )


def _fechada(estado: Mapping[str, Any], aberta: Mapping[str, Any]) -> dict[str, Any]:
    """Sem pergunta aberta, com a de antes a mao para o turno que se repita."""
    return {"mudado_em": estado["turn_id"], "antes": {c: aberta.get(c) for c in ("passo", "em", "mudar")}}


def _pergunta(
    deps: Dependencias,
    estado: Mapping[str, Any],
    aberta: Mapping[str, Any],
    passo: str,
    motivo: str | None,
    *notas: str,
) -> dict[str, Any]:
    delta: dict[str, Any] = {
        "avisos": _avisos_com(estado, DADOS_EM_FALTA),
        "identificacao": {
            **_fechada(estado, aberta),
            "passo": passo,
            "em": deps.relogio(),
            "mudar": aberta.get("mudar") if passo == "nome" else None,
            "motivo": motivo,
            "notas": notas,
        },
    }
    carrinho = estado.get("cart")
    if isinstance(carrinho, Mapping) and float(carrinho.get("expira_at", 0)) > deps.relogio():
        # Quem esta a responder ainda quer o carrinho, como no meio de pagamento.
        delta["cart"] = dict(carrinho, expira_at=deps.relogio() + deps.ttl_do_carrinho_s)
    return delta


def mudar_o_nome(deps: Dependencias, estado: Mapping[str, Any], cart_id: str) -> dict[str, Any]:
    """KAM-398. A pergunta do nome, aberta pelo «Alterar». `mudar` e o carrinho a que se volta."""
    return _pergunta(deps, estado, {"passo": None, "em": 0, "mudar": cart_id}, "nome", "mudar")


async def antes_da_encomenda(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O que falta saber do cliente que tocou num «Confirmar» valido, ou `None` para seguir."""
    if deps.dados_do_cliente is None:
        return None
    try:
        falta = await _chamar(deps, estado, "falta")
    except Exception:  # noqa: BLE001 — a porta ja o registou; sem saber, nao se encomenda
        return {"avisos": _avisos_com(estado, DADOS_INDISPONIVEIS)}
    if not falta:
        return None
    return _pergunta(deps, estado, {"passo": None, "em": 0}, falta[0], None)


async def perguntar_com_o_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-673. A pergunta do que falta, ao lado do carrinho que ia sair com o «Confirmar»; vazio se nada falta.

    Sem se saber, tambem e vazio: o carrinho sai com o botao, e o `confirm_gate` volta a perguntar ao COM.
    """
    try:
        falta = await _chamar(deps, estado, "falta")
    except Exception:  # noqa: BLE001 — a porta ja o registou
        return {}
    if not falta:
        return {}
    # A pergunta que este turno tinha aberta fica a mao: se ele se repete, o `separar` volta a tirar da janela o que la vinha.
    antes = estado.get("identificacao") or {}
    if antes.get("mudado_em") == estado["turn_id"]:
        antes = antes.get("antes") or {}
    aberta = {"passo": antes.get("passo"), "em": antes.get("em") or 0, "mudar": antes.get("mudar")}
    delta = _pergunta(deps, estado, aberta, falta[0], None)
    return {**delta, "identificacao": {**delta["identificacao"], "mudar": None, "com_o_carrinho": True}}


def vai_com_o_carrinho(estado: Mapping[str, Any]) -> bool:
    """Se a pergunta deste turno sai por baixo do carrinho, e nao sozinha."""
    return bool((estado.get("identificacao") or {}).get("com_o_carrinho"))


# --------------------------------------------------------------- o `compose`


def notas_do_turno(estado: Mapping[str, Any]) -> list[dict[str, Any]]:
    """O que se diz antes do carrinho que voltou completo."""
    notas = (estado.get("identificacao") or {}).get("notas") or ()
    return [{"type": "text", "text": TEXTOS_DOS_DADOS[nota]} for nota in notas]


def blocos_da_pergunta(estado: Mapping[str, Any], mudar: str | None = None) -> tuple[dict[str, Any], ...]:
    """A pergunta aberta, com o motivo de se repetir e os botoes dela. **Nunca repete um valor.**

    `mudar` e o «Alterar» do carrinho que se esta a comprar (KAM-673). `None` se nao ha carrinho, ou se ele nao se muda por botao.
    """
    pergunta = estado.get("identificacao") or {}
    passo, motivo = pergunta["passo"], pergunta.get("motivo")
    textos = [TEXTOS_DOS_DADOS[nota] for nota in pergunta.get("notas") or ()]
    campo = "numero" if passo == OUTRO_NUMERO else passo
    if motivo == "mudar":
        textos.append(TEXTOS_DA_REVISAO["nome_mudar"])
    elif motivo == "falha":
        textos.append(TEXTOS_DOS_DADOS["falha"])
    elif motivo == "duvida" and campo != "nome":
        textos += [TEXTOS_DOS_DADOS["duvida"], TEXTOS_DOS_DADOS[passo]]
    else:
        # Sem frase propria para o que falta, repete-se a pergunta como saiu.
        sem_motivo = motivo is None or motivo == "falta" and campo != "nome"
        textos.append(TEXTOS_DOS_DADOS[passo if sem_motivo else f"{campo}_{motivo}"])
    blocos = [{"type": "text", "text": "\n".join(textos)}]
    colega = (BOTAO_HUMANO,) if motivo not in (None, "falha", "mudar", "falta") else ()
    if pergunta.get("mudar"):
        blocos.append(perguntar("ver_o_carrinho", ids=(f"{PREFIXO_DE_ABRIR}{pergunta['mudar']}",)))
    elif passo in ("numero", OUTRO_NUMERO):
        ids = (BOTAO_ESTE_NUMERO, BOTAO_OUTRO_NUMERO) if passo == "numero" else (BOTAO_ESTE_NUMERO,)
        # KAM-673: «Alterar» a seguir aos dois, e o colega no lugar dele para quem recusou.
        ids = (*ids, mudar) if mudar is not None and motivo != "recusa" else ids
        blocos.append(perguntar("numero_do_cliente", ids=ids, saidas=colega if motivo == "recusa" else ()))
    elif passo in SALTAM_SE:
        ids = (f"{PREFIXO_DE_SALTAR}{passo}",) if mudar is None else (f"{PREFIXO_DE_SALTAR}{passo}", mudar)
        blocos.append(perguntar("dado_opcional", ids=ids))
    elif mudar is not None:
        blocos.append(perguntar("confirmar", ids=(mudar, BOTAO_CANCELAR), saidas=colega))
    elif colega:
        blocos.append(perguntar("colega", saidas=colega))
    return tuple(blocos)
