"""O que o cliente **escreve** sobre o carrinho que tem a espera (KAM-392), lido por regras.

O caminho de alterar e de remover e a lista (KAM-375). Isto le as frases de quem escreve em
vez de tocar, porque sem elas o turno fazia o contrario do pedido: «nao quero o perfume»
largava os tres artigos, «afinal so 1 camisa» juntava mais uma, e «tira o arroz» podia sair do
modelo como uma compra. **Nenhuma encomenda se cria por texto**: «finalizar» mostra o resumo.

shortcut: uma mensagem trata uma linha do carrinho, e so com o carrinho a espera; o que nao
casar segue as regras de sempre. Revê-se com as frases que a medicao em `staging` mostrar.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from kamba_core.idx.ajuda import CODIGO_MARCADO

from ...saida import TITULO_DE_REMOVER
from ...tls.vendedor import QUANTIDADE_MAXIMA
from .apoio import Dependencias, _mensagens_deste_turno, com_codigos
from .escolha import _ACRESCENTA, _DE_RESPOSTA, _so_fala_do_artigo
from .leitura import (
    _CORTESIA,
    _VER,
    _SEM_ARTIGO,
    aceitou_o_colega,
    e_uma_compra,
    e_saudacao,
    intencao_por_regras,
    largou_o_carrinho,
    quer_pagar_o_carrinho,
    pediu_cancelamento,
    sem_acento_minusculo,
    so_pede_o_resumo,
)
from .linhas import _N, AO_TODO, NEGA, VERBO_DE_JUNTAR, carrinho_de_partida
from .mudar_unidades import PERCENTAGEM, Mudanca, le_a_mudanca, sem_enfeites
from .quantidade import SEM_QUANTIDADE, Leitura, _singular, corrige_a_quantidade, ler_quantidade, nucleo_do_nome, palavras_soltas

_REMOVER: Final = re.compile(r"\b(?:tira|tire|tirar|retira\w*|retire|remov\w+|apaga\w*|elimin\w+)\b")
_ALTERAR: Final = re.compile(r"\b(?:alter(?:a|ar|e|o)|mud(?:a|ar|e|o)|corrig\w+)\b")
#: KAM-398. O botao «Alterar» do resumo, escrito em vez de tocado.
_ALTERAR_O_PEDIDO: Final = re.compile(
    r"^\W*(?:quero |queria |posso |pode |podia )*(?:alterar|altera|mudar|muda|trocar|corrigir)"
    r"(?: (?:o |a |os |as )?(?:meu |minha |meus )?(?:pedido|encomenda|dados|entrega|morada|nome))?\W*$"
)
#: KAM-398. «mudar o nome», «quero trocar o nome do pedido», «o nome está errado».
_MUDAR_O_NOME: Final = re.compile(
    r"^\W*(?:(?:quero |queria |posso |pode |podia )*(?:alterar|altera|mudar|muda|trocar|troca|corrigir|corrige)"
    r"(?: de| o)?(?: meu)? nome|(?:o )?(?:meu )?nome (?:esta|ficou) (?:errado|mal|mal escrito|trocado))"
    r"(?: (?:do|no|deste|neste) (?:meu )?(?:pedido|encomenda))?\W*$"
)
_MUDAR_O_PONTO: Final = re.compile(
    r"^\W*(?:quero |queria |posso |pode |podia )*(?:alterar|altera|mudar|muda|trocar|troca|escolher)(?: de| o| outro)?"
    r" (?:ponto|local|sitio|lugar|levantamento)(?: (?:de|do|da|onde|levantamento|levantar|vou|recolha|recolher|entrega))*\W*$"
)
#: Quem abriu a lista do «Alterar», ou a dos pontos, e afinal nao muda nada: volta o resumo, porque
#: a pergunta diz que o carrinho fica guardado. «cancelar» e «ja nao quero o pedido» nao casam.
_NADA_A_ALTERAR: Final = re.compile(
    r"^\W*(?:(?:nao|nada|afinal|ok|ja|esquece|obrigado|obrigada)\W+)*"
    r"(?:nao|nada|nenhum|nenhuma|voltar|volta|deixa(?: (?:estar|assim|ficar))?|fica(?: (?:assim|como esta))?|esta (?:bem|bom) assim"
    r"|(?:quero |vou )?(?:mudar|alterar|trocar)(?: (?:nada|de ponto|o ponto))?)\W*$"
)
_CORRIGE: Final = re.compile(r"\b(?:afinal|so|sao|apenas|em vez|digo|alias)\b|^\W*nao\W")
#: «altera o arroz para 3»: o `quantidade.py` le esse «para» como rotulo de outra coisa.
_PASSA_A: Final = re.compile(r"\bpara (\d{1,4})\W*$")
#: KAM-682. A resposta a «peça menos unidades», sem dizer quantas.
_MENOS: Final = re.compile(
    r"^\W*(?:(?:quero|queria|peco|levo|pode ser|entao|com|um pouco) )*menos(?: unidades?| quantidades?| artigos?)?\W*$"
)
_TUDO: Final = re.compile(r"\b(?:tudo|todos|todas)\b")
#: «tira um artigo»: o artigo inteiro, ou uma unidade dele.
_UM_ARTIGO: Final = re.compile(r"\b(?:artigo|produto|item|itens|linha|coisa)s?\b")
_NENHUMA: Final = re.compile(r"^\W*(?:0|zero|nenhum|nenhuma)\W*$")
_SIM: Final = re.compile(r"^\W*(?:sim|ok|okay|quero|certo|esta bem|pode ser|sim,? quero)\W*$")
#: KAM-461. «nao tires a azul» e «nao e a azul que quero tirar» nomeiam o artigo que e para
#: ficar. Com virgula («nao, tira a azul») o «nao» e outra frase.
_NAO_TIRAR: Final = re.compile(
    r"\b(?:nao|nunca) (?:\w+ ){0,2}(?:tir|retir|remov|apag)\w*|\bnao (?:e|era) .*\b(?:tirar|remover|retirar)\b"
)
#: O nome vem ao lado do que se faz aos **outros**, ou de um «sem»: «tira tudo menos a azul», «a
#: azul fica, tira o resto», «nao quero ficar sem a azul».
_TROCA_O_SENTIDO: Final = re.compile(
    r"\b(?:menos|excep?to|salvo|sem|perder|outr[ao]s?|resto|restantes?|tudo|so quero)\b"
)
_DEIXA_FICAR: Final = re.compile(r"\b(?:mant\w+|deix\w+|fic\w+|guard\w+)\b")
_NAO_FICA: Final = re.compile(
    r"\bnao (?:(?:a|o|as|os|vou|me|quero|queria) ){0,2}(?:quer\w*|fic\w+|mant\w+|deix\w+|guard\w+|lev\w+)\b"
)
_MANTER: Final = re.compile(r"\b(?:mant\w+|deix\w+|fic\w+|guard\w+|quero|queria|prefiro|levo)\b")
#: Um «nao» sozinho a «tirar ou manter?»: nada se tira.
_SO_NAO: Final = re.compile(r"^\W*nao(?: quero)?\W*$")
#: A «que artigo quer tirar?», quem nao quer tirar nenhum.
_NADA_A_TIRAR: Final = re.compile(r"\b(?:nada|nenhum|nenhuma|deixa)\b")
#: KAM-685. As respostas a «ficar com 4 ou juntar mais 4?».
_JUNTAR: Final = re.compile(rf"\b(?:mais|tambem|outr[ao]s?)\b|\+|{VERBO_DE_JUNTAR.pattern}")
_NAO_JUNTAR: Final = re.compile(
    rf"\b(?:nao|sem) (?:(?:e|era|quero|queria|para|as|os|preciso|pode) ){{0,3}}(?:{VERBO_DE_JUNTAR.pattern}|mais \d)|{VERBO_DE_JUNTAR.pattern} nao\b"
)
_SO_ESSAS: Final = re.compile(r"\b(?:fic\w+|so|apenas|substitu\w+|troc\w+)\b")
#: «não, 4» e «sim, junta»: o que conta vem depois.
_ANTES_DA_RESPOSTA: Final = re.compile(r"^\W*(?:(?:nao|sim|ok)\s*[,.;:!]+\s*|nao (?=\d))(?=\w)")
#: «ficar com 5», «trocar para 5»: o `quantidade.py` le esse «com» como rotulo de outra coisa.
_ANTES_DO_NUMERO: Final = re.compile(rf"\b(?:com|para|a|as|os|ao|aos) (?=(?:so )?{_N})")
#: «nao quero 3, quero 4», «nao quero 3, so 2», «nao quero 3 mas sim 4».
_DEPOIS_DE_CORRIGIR: Final = re.compile(
    rf"\bnao quero\b(?P<recusa>.*)\b(?:quero\b|(?<!nao quero )(?:so|sao|apenas|prefiro|levo|mas(?: sim)?) (?={_N}))(?P<novo>.*)$"
)
_RECUSA_COM_NUMERO: Final = re.compile(r"\bnao quero\b.*\d")
#: KAM-689. O que se cancela, ate ao fim da oracao: «cancela **o cabo**, obrigado». O «não quero…» sem o «já» e do KAM-587,
#: que pergunta se e para esvaziar.
_DESISTE: Final = re.compile(r"\b(?:ja nao quero|cancel\w*|anul\w*|desist\w*)\b(.*)", re.DOTALL)
_FIM_DA_ORACAO: Final = re.compile(r"[,.;:!?\n]|\b(?:porque|pois|que|e|mas)\b")
#: Um nome com determinante, ou com um numero: «o cabo», «1 cabo». «cancela irmão» nao traz nenhum, e «esta» pode ser «está caro».
_UM_NOME: Final = re.compile(rf"\b(?:[oa]s?|d[oa]s?|d?ess[ae]s?|d?estes?|destas?|d?aquel[ae]s?|{_N}) (?:(?:minh|me|noss|voss)(?:a|as|u|us|o|os) )?(?P<nome>[a-z]{{3,}})")
_E_O_CARRINHO: Final = frozenset(
    "carrinho encomenda pedido compra tudo todo toda nada nenhum nenhuma negocio resto outro outra".split()
)
_DA_ENTREGA: Final = frozenset("entrega morada endereco levantamento pagamento referencia transferencia".split())
_COMO_ESTA: Final = re.compile(r"\b(?:assim|como esta|que (?:ja )?(?:la )?(?:tenho|esta))\b")
_EM_VEZ: Final = re.compile(rf"\bem vez d(?:e|as|os) {_N}")
_DA_QUANTIDADE: Final = frozenset(
    "ao todo total em vez estas estes essas esses substitui substituir troca trocar quantidade tudo junto juntas juntos sao "
    "errei enganei engano desculpa desculpe assim como tenho la".split()
)
#: A resposta directa a «que artigo quer tirar?»: o nome, e a volta dele so isto.
_SO_O_NOME: Final = frozenset(
    "o a os as um uma esse essa este esta aquele aquela do da dos das sim ok entao pode ser "
    "tambem por favor pfv faz se obrigado obrigada artigo produto unidade unidades".split()
)
#: As outras palavras com que se fala do artigo sem mudar de assunto.
_SOBRE_O_ARTIGO: Final = frozenset(
    "nao menos excepto exceto salvo tudo todos todas eu com prefiro escolho gosto carrinho nada nenhum "
    "nenhuma nunca que ja mais sem perder resto restante restantes outra outras outro outros lo la los "
    "las era vou estar isso disso".split()
)
#: As palavras de um «altera a quantidade» ou «remover um artigo» que nao nomeiam nada.
_DO_CARRINHO: Final = frozenset("carrinho item itens linha compra pedido lista coisa".split())


def pedido_escrito(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """`{accao, sku, n, repetir}` do que o cliente escreveu sobre o carrinho, ou `None`.

    `accao`: `ver`, `rever`, `nome` e `ponto` (KAM-398), `alterar`, `remover`, `duvidar` (tirar ou manter?), `juntar` ou `qtd` (o total da linha). `repetir`: a mensagem
    trazia tambem outro pedido, que fica por tratar e se diz.
    """
    if estado.get("input_kind") != "text" or estado.get("stage") != "awaiting_confirm":
        return None
    vivo = carrinho_de_partida(deps, estado)
    if vivo is None:
        return None
    textos = _mensagens_deste_turno(estado)
    if any(intencao_por_regras(t) == "humano" for t in textos):
        return None
    if (juntos := _num_lote(vivo, [com_codigos(deps, t) for t in textos])) is not None:
        return juntos
    lidos = {
        i: lido
        for i, t in enumerate(textos)
        if (lido := _ler(estado, vivo, com_codigos(deps, t), com_revisao=deps.revisao, com_nome=deps.dados_do_cliente is not None))
    }
    if not lidos:
        return None
    # KAM-638. O resumo sai no fim de qualquer pedido: o que so o pede nao passa a frente dos outros.
    resumo = {i for i, t in enumerate(textos) if _fica_respondida(estado, t)}
    qual = next((i for i in lidos if i not in resumo), next(iter(lidos)))
    por_tratar = [t for i, t in enumerate(textos) if i != qual and i not in resumo]
    if qual in resumo and any(e_uma_compra(t, com_carrinho=True) for t in por_tratar):
        return None  # «ok» e «quero 1 cabo»: e uma compra, e acaba no resumo
    return dict(lidos[qual], repetir=lidos[qual]["repetir"] or bool(por_tratar))


def _fica_respondida(estado: Mapping[str, Any], texto: str) -> bool:
    """Se o resumo do carrinho responde a mensagem toda: «ok», «bom dia», «quanto fica tudo?» (KAM-638)."""
    dito = sem_acento_minusculo(texto)
    if _CORTESIA.match(dito) or e_saudacao(texto) or so_pede_o_resumo(texto):
        return True
    return bool(_SIM.match(dito)) and not aceitou_o_colega(estado, texto)


def _ler(
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any],
    texto: str,
    *,
    com_revisao: bool = False,
    com_nome: bool = False,
) -> dict[str, Any] | None:
    if largou_o_carrinho(texto):
        return None  # «apaga o carrinho» larga-o todo, e nao uma linha
    dito = sem_acento_minusculo(texto)
    if PERCENTAGEM.search(dito):
        return None  # «tira 10%» e o preco
    if com_revisao and com_nome and _MUDAR_O_NOME.match(dito):
        return {"accao": "nome", "sku": None, "n": None, "repetir": False}
    if com_revisao and _ALTERAR_O_PEDIDO.match(dito):
        return {"accao": "rever", "sku": None, "n": None, "repetir": False}
    if com_revisao and vivo.get("levantamento_ponto_id") and _MUDAR_O_PONTO.match(dito):
        return {"accao": "ponto", "sku": None, "n": None, "repetir": False}
    ultima = estado.get("ultima_oferta") or {}
    if com_revisao and ultima.get("escolher") == "rever" and _NADA_A_ALTERAR.match(dito):
        return {"accao": "ver", "sku": None, "n": None, "repetir": False}
    qtys = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]}

    def pedir(accao: str, sku: str | None = None, n: int | None = None) -> dict[str, Any]:
        if sku is None and accao != "ver" and len(qtys) == 1:
            sku = next(iter(qtys))
        return {"accao": accao, "sku": sku, "n": n, "repetir": False}

    mostrado = ultima["sku"] if ultima.get("alterar") and ultima.get("sku") in qtys else None
    if mostrado and _NENHUMA.match(dito):
        return pedir("remover", mostrado)
    if _VER.search(dito) or quer_pagar_o_carrinho(texto):
        return pedir("ver")
    if ultima.get("escolher") == "ficar_ou_juntar" and ultima.get("alvo") in qtys and ultima.get("turn_id") != estado.get("turn_id"):
        alvo = str(ultima["alvo"])
        nome = next(o["nome"] for o in vivo["ofertas"] if o["sku"] == alvo)
        if (resposta := _ficar_ou_juntar(texto, str(nome), int(ultima["n"]), qtys[alvo])) is not None:
            return pedir(resposta[0], None if resposta[0] == "ver" else alvo, resposta[1])
    if vivo.get("acima_do_maximo") and _MENOS.match(dito):
        return pedir("alterar")
    if _SIM.match(dito) and ultima.get("escolher") == "duvidar" and ultima.get("alvo") in qtys:
        return pedir("duvidar", ultima["alvo"])  # «sim» a «tirar ou manter?» nao diz qual
    if _SIM.match(dito) and not ultima.get("sku") and not aceitou_o_colega(estado, texto):
        return pedir("ver")

    a_vista = ultima.get("sku")
    corrigida = None if a_vista and a_vista not in qtys else corrige_a_quantidade(texto)
    if corrigida is not None and not corrigida.acima:
        # KAM-674. Com varios artigos pergunta-se em qual, e o numero fica para a resposta.
        return pedir("qtd" if corrigida.valor and len(qtys) == 1 else "alterar", n=corrigida.valor)

    nomeados = _nomeados(vivo, dito)
    sku = nomeados[0] if len(nomeados) == 1 else None
    nome = next((o["nome"] for o in vivo["ofertas"] if o["sku"] == sku), "")
    lida = ler_quantidade(texto, nome, resposta=True) if sku else SEM_QUANTIDADE
    n = lida.valor
    so_dele = sku is not None and _so_fala_do_artigo(dito, nome)
    tira, muda = bool(_REMOVER.search(dito)), bool(_ALTERAR.search(dito))

    escolher = ultima.get("escolher")
    alvo_da_duvida = ultima.get("alvo") if escolher == "duvidar" else None
    if alvo_da_duvida in qtys and nomeados in ([], [alvo_da_duvida]):
        # KAM-461. Antes do cancelamento: aqui «deixa estar» e manter, e «ja nao quero» e tirar.
        resposta = _tirar_ou_manter(vivo, dito)
        if resposta is not None:
            return pedir(resposta, None if resposta == "ver" else alvo_da_duvida)
    if (
        escolher == "remover"
        and not nomeados
        and (_NADA_A_TIRAR.search(dito) or _NAO_TIRAR.search(dito) or _SO_NAO.match(dito))
        and _so_fala_disto(dito, vivo)
    ):
        return pedir("ver")
    unico = vivo["ofertas"][0]["nome"] if len(qtys) == 1 else ""
    de_fora = bool(a_vista) and a_vista not in qtys
    tem = qtys[sku] if sku else next(iter(qtys.values())) if len(qtys) == 1 else None
    mudanca = le_a_mudanca(texto, tem, nome or unico, outro_a_vista=de_fora)
    if mudanca is not None and (mudanca.accao in ("tirar", "perguntar") or not de_fora):
        return pedir(*_da_mudanca(mudanca, qtys, sku, mostrado))
    if not nomeados and pediu_cancelamento(texto) and (cancela := _o_que_cancela(dito)) is not None:
        # KAM-689. «cancela o cabo», sem cabo no carrinho, nao o esvazia: ou recusa o que se mostrou, ou pergunta-se.
        return pedir("ver") if de_fora or cancela in _DA_ENTREGA else pedir("duvidar" if len(qtys) == 1 else "remover")
    if sku and (
        _NAO_TIRAR.search(dito)
        or _TROCA_O_SENTIDO.search(dito) and (tira or pediu_cancelamento(texto) or escolher == "remover")
        or tira and _DEIXA_FICAR.search(dito) and not _NAO_FICA.search(dito)
    ):
        return pedir("duvidar", sku)
    if pediu_cancelamento(texto) and (nomeados or _RECUSA_COM_NUMERO.search(dito)):
        depois = _DEPOIS_DE_CORRIGIR.search(dito)
        novo = ler_quantidade(depois["novo"], nome, resposta=True).valor if depois else None
        if novo is not None and re.search(r"\bmais\b", depois["novo"]):  # type: ignore[index]
            return pedir("alterar", sku)  # «nao quero 3, quero mais 1»: uma, ou quatro?
        if novo is not None and _so_fala_do_artigo(depois["novo"], nome):  # type: ignore[index]
            # «nao quero 2 perfumes, quero 3»: o numero novo e do mesmo artigo.
            rejeitado = ler_quantidade(depois["recusa"], resposta=True).valor  # type: ignore[index]
            if sku is None and mostrado and len(qtys) > 1 and rejeitado not in (None, qtys[mostrado]):
                return pedir("alterar", n=novo)  # KAM-684: as que recusa nao sao as do artigo mostrado
            return pedir("qtd", sku or mostrado, novo) if sku or mostrado else pedir("alterar")
        recusadas = ler_quantidade(dito.partition("nao quero")[2], nome, resposta=True)
        if not nomeados or (sku and depois is None and recusadas != SEM_QUANTIDADE and qtys[sku] > 1):
            return pedir("alterar", sku)  # KAM-684: «não quero 3 camisas» diz quantas nao quer, e nao que as quer fora
        lido = pedir("remover", sku)
        # «ja nao quero a camisa, quero o vestido»: o segundo pedido fica por tratar.
        lido["repetir"] = depois is not None
        return lido
    if tira or muda:
        if not nomeados and _TUDO.search(dito):
            return pedir("ver")  # o «Cancelar» que larga tudo esta no resumo
        if not nomeados:
            return _sem_dizer_qual(vivo, texto, qtys, tira, pedir) if _so_do_carrinho(dito) else None
        if sku is None:
            return pedir("remover" if tira else "alterar")
        if tira:
            # «tira 1 camisa» de tres deixa duas; sem numero, sai a linha.
            accao, resta = ao_tirar(lida, qtys[sku])
            return pedir(accao, sku, resta)
        passa = _PASSA_A.search(dito)
        n = int(passa[1]) if passa else n
        return pedir("qtd", sku, n) if n else pedir("alterar", sku)
    if _ACRESCENTA.search(dito) and "?" not in texto:
        # «mais 2» logo a seguir ao resumo, ou «mais uma camisa azul».
        alvo = sku if so_dele else mostrado if _so_fala_do_artigo(dito, "") else None
        mais = ler_quantidade(texto, nome, resposta=True).valor
        if alvo and mais:
            return pedir("juntar", alvo, mais)
    if escolher in ("remover", "duvidar") and nomeados and _so_fala_disto(dito, vivo):
        # KAM-461. A resposta escrita a «que artigo quer tirar?»: so o nome tira, e so a essa
        # pergunta. Com outro verbo («quero a azul»), ou com dois artigos, pergunta-se.
        if sku is None:
            return pedir("remover")
        directa = "?" not in texto and set(palavras_soltas(dito)) <= _SO_O_NOME | nucleo_do_nome(nome)
        if directa and escolher == "remover":
            accao, resta = ao_tirar(lida, qtys[sku])
            return pedir(accao, sku, resta)
        return pedir("duvidar", sku)
    if not so_dele:
        return None
    if escolher == "alterar":
        # A resposta escrita a «que artigo?».
        accao, n = ao_dizer_qual(numero_por_atribuir(estado), lida, qtys[sku])
        return pedir(accao, sku, n)
    if n is not None and _CORRIGE.search(dito):
        return pedir("qtd", sku, n)
    return None


def _da_mudanca(
    mudanca: Mudanca, qtys: Mapping[str, int], sku: str | None, mostrado: str | None
) -> tuple[str, str | None, int | None]:
    """KAM-689. A accao do carrinho de uma `Mudanca`. Sem se saber o artigo, pergunta-se em qual, e o numero espera."""
    n = mudanca.n
    alvo = sku or (next(iter(qtys)) if len(qtys) == 1 else None)
    if mudanca.accao == "juntar":
        alvo = alvo or mostrado  # «mais 1», logo a seguir ao resumo
        return ("juntar", alvo, n) if alvo else ("alterar", None, None)
    if mudanca.accao == "perguntar" or n is None:
        return "alterar", alvo, None
    if mudanca.accao == "ficar_ou_juntar":
        return "ficar_ou_juntar", alvo, n
    if alvo is None:
        return "alterar", None, -n if mudanca.accao == "tirar" else n
    if mudanca.accao == "ficar":
        return "qtd", alvo, n
    accao, resta = ao_tirar(Leitura(n), qtys[alvo])
    return accao, alvo, resta


def _o_que_cancela(dito: str) -> str | None:
    """O nome que «cancela…» traz e que nao e o carrinho: «cabo», de «cancela o cabo» e de «cancela o pedido do cabo»."""
    desiste = _DESISTE.search(dito)
    oracao = _FIM_DA_ORACAO.split(sem_enfeites(desiste[1]), maxsplit=1)[0] if desiste else ""
    conhecidas = _SEM_ARTIGO | _DE_RESPOSTA | _DO_CARRINHO | _E_O_CARRINHO
    nomes = [_singular(m["nome"]) for m in _UM_NOME.finditer(oracao)]
    return next((p for p in nomes if p not in conhecidas and p + "s" not in conhecidas), None)


def _sem_dizer_qual(
    vivo: Mapping[str, Any], texto: str, qtys: Mapping[str, int], tira: bool, pedir: Callable[..., dict[str, Any]]
) -> dict[str, Any]:
    """«tira 1», «tira», «muda a quantidade», sem o nome do artigo.

    KAM-684. Um numero sao unidades, e so esvazia o carrinho quem tira todas: «tira 1» de tres deixa duas. «tira um
    artigo», de uma so linha com varias unidades, tanto pode ser uma como a linha, e pergunta-se com quantas fica.
    """
    dito = sem_acento_minusculo(texto)
    n = ler_quantidade(texto, resposta=True)
    varias = max(qtys.values()) > 1
    o_artigo = _UM_ARTIGO.search(dito) is not None
    if dito.strip() == sem_acento_minusculo(TITULO_DE_REMOVER):
        n = SEM_QUANTIDADE  # o titulo do botao, escrito, faz o mesmo que o toque
    if tira and n != SEM_QUANTIDADE:
        if len(qtys) == 1:
            accao, resta = ("alterar", None) if varias and o_artigo and n.valor == 1 else ao_tirar(n, next(iter(qtys.values())))
            return pedir(accao, n=resta)
        if varias and not o_artigo:
            return pedir("alterar", n=-n.valor if n.valor else None)  # quantas saem, a espera do artigo
    # KAM-682. A quem se pediu menos unidades, «tira» nao e esvaziar o carrinho.
    so_menos = vivo.get("acima_do_maximo") and varias and len(qtys) == 1
    return pedir("remover" if tira and not so_menos else "alterar")


def ao_tirar(lida: Leitura, tem: int) -> tuple[str, int | None]:
    """KAM-684. «tira 1» de uma linha com `tem`: a accao e com quantas fica. So sai inteira sem numero, ou com todas."""
    if lida == SEM_QUANTIDADE or lida.valor == tem:
        return "remover", None
    return ("alterar", None) if lida.valor is None or lida.valor > tem else ("qtd", tem - lida.valor)


def ao_dizer_qual(por_atribuir: int | None, lida: Leitura, tem: int) -> tuple[str, int | None]:
    """A accao quando se diz o artigo a «de que artigo?», com o numero dito antes. Negativo: as unidades a tirar."""
    if por_atribuir is not None and por_atribuir < 0:
        if lida not in (SEM_QUANTIDADE, Leitura(-por_atribuir)):
            return "alterar", None
        return ao_tirar(Leitura(-por_atribuir), tem)
    n = lida.valor or por_atribuir
    return ("alterar", None) if n is None else ("qtd", n)


def numero_por_atribuir(estado: Mapping[str, Any]) -> int | None:
    """KAM-674. O numero de «afinal são 3», a espera de se dizer em qual: so vale na resposta logo a seguir.

    Negativo, as unidades a tirar (KAM-684).
    """
    ultima = estado.get("ultima_oferta") or {}
    if ultima.get("escolher") != "alterar" or not ultima.get("n"):
        return None
    return int(ultima["n"]) if int(estado.get("turn_seq") or 0) - int(ultima.get("turno") or 0) == 1 else None


def _num_lote(vivo: Mapping[str, Any], textos: list[str]) -> dict[str, Any] | None:
    """KAM-674. «afinal são 3» e «da camisa azul», em duas mensagens do mesmo turno."""
    if len(textos) != 2:
        return None
    for numero, artigo in (textos, textos[::-1]):
        corrigida, nomeados = corrige_a_quantidade(numero), _nomeados(vivo, sem_acento_minusculo(artigo))
        if corrigida is None or not corrigida.valor or len(nomeados) != 1:
            continue
        nome = next(o["nome"] for o in vivo["ofertas"] if o["sku"] == nomeados[0])
        if set(palavras_soltas(artigo)) <= _SO_O_NOME | nucleo_do_nome(nome) and "?" not in artigo:
            return {"accao": "qtd", "sku": nomeados[0], "n": corrigida.valor, "repetir": False}
    return None


def _tirar_ou_manter(vivo: Mapping[str, Any], dito: str) -> str | None:
    """`remover`, `ver` (manter) ou `duvidar` da resposta escrita a «tirar ou manter?»; `None` se nao e resposta."""
    dito = dito.replace("-", " ")  # «tira-a», «mantê-lo»
    if not _so_fala_disto(dito, vivo):
        return None
    if _NAO_TIRAR.search(dito) or _SO_NAO.match(dito):
        return "ver"
    if _TROCA_O_SENTIDO.search(dito):
        return "duvidar"
    if _REMOVER.search(dito) and not _DEIXA_FICAR.search(dito) or _NAO_FICA.search(dito):
        return "remover"
    if _REMOVER.search(dito):
        return "duvidar"
    return "ver" if _MANTER.search(dito) else None


def _ficar_ou_juntar(texto: str, nome: str, n: int, tem: int) -> tuple[str, int | None] | None:
    """KAM-685. A resposta escrita a «ficar com `n` ou juntar mais `n`?», com `tem` no carrinho: a accao e as unidades.

    `None` se fala de outra coisa. **Um numero que se escreveu nunca se troca pelo da pergunta**: o que nao se le com
    certeza pergunta-se outra vez, com os dois botoes.
    """
    outra_vez = ("ficar_ou_juntar", n)
    dito = sem_acento_minusculo(texto).replace("-", " ")  # «juntá-las»
    conhecidas = _SO_O_NOME | _SOBRE_O_ARTIGO | _SEM_ARTIGO | _DE_RESPOSTA | _DA_QUANTIDADE | nucleo_do_nome(nome)
    if not all(
        p in conhecidas or p + "s" in conhecidas or _MANTER.fullmatch(p) or _JUNTAR.fullmatch(p) for p in palavras_soltas(dito)
    ):
        return None
    if "?" in dito or "menos" in dito:
        return outra_vez
    dito = _EM_VEZ.sub("", _ANTES_DA_RESPOSTA.sub("", dito)).strip()
    sem_rotulo = _ANTES_DO_NUMERO.sub("", dito)
    lido = ler_quantidade(sem_rotulo, nome, resposta=True)
    if lido.acima:
        return "juntar", QUANTIDADE_MAXIMA  # nao cabe, e e isso que se diz
    unidades = lido.valor
    com_numero = re.search(rf"\b{_N}", sem_rotulo) is not None
    if _NENHUMA.match(dito) or _SO_NAO.match(dito) or (
        not com_numero and (_NADA_A_TIRAR.search(dito) or _COMO_ESTA.search(dito))
    ):
        return "ver", None
    if com_numero and unidades is None:
        return outra_vez
    if _NAO_JUNTAR.search(dito):
        return "qtd", unidades or n
    if NEGA.search(dito):
        return outra_vez
    junta = _JUNTAR.search(dito)
    if junta and unidades is None and junta[0].startswith("outr"):
        return None  # «outro produto»
    if junta and AO_TODO.search(dito):
        return "qtd", unidades or n
    if junta and "mais" not in dito and unidades not in (None, n):
        # «juntar às 3» fala das que ja la estao, e «juntar, ficam 7» do total.
        return ("qtd", tem + n) if unidades in (tem, tem + n) else outra_vez
    if junta:
        return "juntar", unidades or n
    if unidades is not None:
        return "qtd", unidades
    return ("qtd", n) if _SO_ESSAS.search(dito) else outra_vez


def _so_fala_disto(dito: str, vivo: Mapping[str, Any]) -> bool:
    """Se o texto so fala de artigos do carrinho, e de os tirar ou manter (KAM-461).

    «quanto custa a azul?» e «quero uma camisa vermelha» mudam de assunto, e seguem.
    """
    nomes = set().union(*(nucleo_do_nome(o["nome"]) for o in vivo["ofertas"]))
    conhecidas = _SO_O_NOME | _SOBRE_O_ARTIGO | _SEM_ARTIGO | _DE_RESPOSTA | nomes
    return all(
        p in conhecidas or p.isdigit() or p + "s" in conhecidas or _MANTER.fullmatch(p) or _REMOVER.fullmatch(p)
        for p in palavras_soltas(dito)
    )


def _nomeados(vivo: Mapping[str, Any], dito: str) -> list[str]:
    """Os `sku` do carrinho que o texto nomeia: os que casam mais palavras do nome."""
    palavras = set(palavras_soltas(dito))
    casam = {str(o["sku"]): len(nucleo_do_nome(o["nome"]) & palavras) for o in vivo["ofertas"]}
    melhor = max(casam.values(), default=0)
    return [s for s, quantas in casam.items() if melhor and quantas == melhor]


def _so_do_carrinho(dito: str) -> bool:
    """Se o texto so tem palavras do carrinho: «tira uma foto» e «mudar a morada» nao sao dele."""
    return all(
        p in _SEM_ARTIGO | _DE_RESPOSTA | _DO_CARRINHO
        or p + "s" in _SEM_ARTIGO
        or p.startswith(CODIGO_MARCADO)
        or _REMOVER.fullmatch(p)
        or _ALTERAR.fullmatch(p)
        for p in palavras_soltas(dito)
    )
