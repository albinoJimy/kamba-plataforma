"""As perguntas do Vendedor, cada uma com a forma declarada (KAM-458).

**Uma pergunta nova entra aqui antes de entrar no `compose`.** Um no diz o nome da pergunta e
as opcoes; a forma decide-a o `kamba_agr.escolhas`. Uma forma fixa leva a razao escrita, e a de
texto livre tambem se declara. O `test_escolhas` percorre esta tabela, os textos do Vendedor e
os blocos do `compose`, e falha com uma pergunta por declarar.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from ... import metricas as metricas_mod
from ...escolhas import LISTA, SAIDAS, TEXTO, Aberta, Pergunta
from ...saida import OPCAO_VER_O_MENU, PREFIXO_DE_MANTER, PREFIXO_DE_MUDAR, PREFIXO_DE_SEGUIR
from .apoio import Dependencias

_DECLARADAS: Final = (
    Pergunta(
        "resultados",
        LISTA,
        "cada linha leva o preço, que um botão não mostra",
    ),
    # KAM-413. O que juntar ao carrinho, uma vez por carrinho.
    Pergunta(
        "sugestao",
        LISTA,
        "cada linha leva o preço, que um botão não mostra",
        textos=("juntar",),
    ),
    # KAM-387. Quando a pesquisa nao da nada: ate tres, e o colega no fim.
    Pergunta(
        "categorias",
        LISTA,
        "são até nove e o colega no fim, e a mesma pergunta não muda de forma com o que a loja tem",
        textos=("categorias", "categorias_sem_stock", "o_que_vende"),
    ),
    Pergunta(
        "quantidades",
        LISTA,
        "são até dez números, e a mesma pergunta não muda de forma com o stock",
        textos=(
            "passo_seguinte",
            "quantas_unidades",
            "quantas_na_lista",
            "quantas_na_lista_ou_mais",
            "menos_na_lista",
            "menos_na_lista_ou_mais",
            "menos_por_escrito",
            "quantas_do_artigo",
            "quantas_do_artigo_ou_mais",
            "so_desta",
        ),
    ),
    # KAM-388. O artigo escolhido. Com uma opcao so, seguir por ela era decidir pelo cliente.
    Pergunta("artigo", efeito=True, textos=("o_que_fazer", "sem_detalhes")),
    # KAM-389. Um eixo de cada vez. Uma opcao so e a ultima pagina, ou o que resta de uma recusa.
    Pergunta("variante", efeito=True, textos=("qual", "esgotado", "inexistente")),
    # KAM-384. Uma imagem que nenhum passo usa.
    Pergunta("imagem", textos=("MSG_IMAGEM_RECEBIDA", "MSG_IMAGEM_POR_PAGAR", "MSG_IMAGEM_OU_COMPROVATIVO")),
    Pergunta(
        "carrinho_mudar", LISTA, "são quatro opções, e o ecrã está aprovado assim", textos=("mudar_o_que", "nenhum_com_tudo", "nenhum_com_o_artigo", "unidades_passam_o_maximo", "pedido_passa_o_maximo", "artigo_passa_o_maximo", "entrega_passa_o_maximo")
    ),
    Pergunta(
        "carrinho_alterar",
        LISTA,
        "são os artigos do carrinho, de um a dez, com nomes que não cabem num botão",
        textos=("alterar_qual",),
    ),
    Pergunta(
        "carrinho_remover",
        LISTA,
        "são os artigos do carrinho, de um a dez, com nomes que não cabem num botão",
        textos=("remover_qual",),
    ),
    Pergunta(
        "alterar_o_pedido",
        LISTA,
        "a lista cresce com a modalidade e a morada, e não muda de forma a cada uma",
        textos=("alterar_o_que",),
    ),
    Pergunta("tirar_ou_manter", textos=("tirar_ou_manter",)),
    Pergunta("ficar_ou_juntar", textos=("ficar_ou_juntar",)),
    # Uma opcao so, que volta a ler os pontos, ou a guardar a zona: nao se pode seguir por ela sem o toque.
    Pergunta("ver_o_carrinho", efeito=True, textos=("ponto_por_ler", "por_ler", "nome_mudar")),
    Pergunta(
        "ponto",
        LISTA,
        "cada linha leva a morada e as horas de hoje, que um botão não mostra; com um só, já "
        "se perdeu o que o cliente tinha escolhido, e a troca é dele",
        textos=("qual_ponto", "ponto_indisponivel", "ponto_sem_tudo"),
    ),
    Pergunta("modalidade", textos=("qual_modalidade",)),
    # Uma so opcao, e o cliente e que decide se muda de ideias: pergunta-se na mesma.
    Pergunta("fora_das_zonas", efeito=True, textos=("ou_levantar",)),
    Pergunta("zona", LISTA, "cada linha leva o preço, que um botão não mostra", textos=("qual_zona",)),
    Pergunta(
        "bairro",
        LISTA,
        "são até nove bairros, e a mesma pergunta não muda de forma com a zona",
        textos=("qual_bairro",),
    ),
    # KAM-598. So o cliente diz se o que escreveu e a morada.
    Pergunta("morada_certa", textos=("e_esta_a_morada",)),
    Pergunta("meio", efeito=True, textos=("qual_meio",)),
    Pergunta(
        "mudar_de_meio",
        efeito=True,
        textos=("mudar_para", "indisponivel_no_pedido"),
    ),
    Pergunta("confirmar", efeito=True),
    # KAM-393. Escreve-a o COM, com botoes; aqui so se le o toque.
    Pergunta("lembrete_do_carrinho"),
    # KAM-394. Os dados do cliente. O nome e os outros valores sao texto livre.
    Pergunta(
        "numero_do_cliente",
        efeito=True,
        textos=("numero", "outro_numero", "numero_invalido", "numero_recusa"),
    ),
    Pergunta(
        "dado_opcional",
        efeito=True,
        textos=(
            "segundo_contacto",
            "email",
            "observacoes",
            "segundo_contacto_invalido",
            "email_invalido",
            "observacoes_invalido",
        ),
    ),
    Pergunta("apagar_dados", efeito=True, textos=("apagar",)),
    Pergunta("orcamento", efeito=True, textos=("MSG_ORCAMENTO_OFERTA",)),
    Pergunta("aceitar_orcamento", efeito=True),
    Pergunta("ver_mais"),
    Pergunta(
        "colega",
        textos=(
            "MSG_FORA_DE_AMBITO",
            "continuo_sem_perceber",
            "sou_automatico_a_meio",
            "MSG_SAIDA_BLOQUEADA",
            "MSG_ABUSO",
            "ORCAMENTO_INDISPONIVEL",
            "por_verificar",
            "por_actualizar",
            "continua",
            "continuam",
            "continuam_e_mais",
            "por_confirmar",
            "por_achar",
            "nenhum",
            "acima_do_maximo",
            "falha_de_momento",
            "prazo_passou",
            "pagamento_indisponivel",
            "comprovativo_indisponivel",
            "sem_pedidos",
            "sem_pontos",
            "ou_um_colega",
            "sem_meios",
            "nao_ha_outra",
            "ja_nao_muda",
            "por_aceitar",
            "por_mudar",
            "nome_recusa",
            "nif_recusa",
            "por_apagar",
            "por_copiar",
            "pedido",
            "reembolso",
            "ja_pedido",
            "recusa_em_verificacao",
            "recusa_com_recebido",
            "recusa_em_entrega",
            "recusa_entregue",
            "recusa_expirada",
            "recusa_outra",
            "pos_venda",
            "mudar_a_entrega",
            "corrigir_dados",
            "desconto",
            "dia_da_entrega",
            "taxas_por_ler",
        ),
    ),
    # KAM-383: o de entrada, com cinco opcoes, sai em lista; o do modo degradado, com tres, em botoes.
    Pergunta("menu", textos=("menu", "sou_automatico")),
    Pergunta("retoma", textos=("o_que_fazer_agora",)),
    Pergunta("repetida", textos=("qual_das_opcoes", "dia_com_a_loja", "paga_se_depois", "toque_para_pedir", "toque_para_escolher", "quer_esvaziar", "o_que_quer", "um_colega", "por_exemplo", "por_exemplo_com_opcoes")),
    Pergunta(
        "pedidos",
        LISTA,
        "cada linha leva o estado e o total, que um botão não mostra",
        textos=("escolha_o_pedido", "ha_mais_pedidos"),
    ),
    Pergunta(
        "pedido_pago",
        LISTA,
        "cada linha leva o estado e o total, que um botão não mostra",
        textos=("qual_pagou", "um_de_cada_vez"),
    ),
    Pergunta("pedido_accoes", efeito=True),
    # KAM-399. Escreve-as o `safe_reply` e o `payment_resume` (`cancelar_encomenda.py`).
    Pergunta(
        "qual_cancelar",
        LISTA,
        "cada linha leva o estado e o total, que um botão não mostra",
        textos=("qual_cancelar", "qual_tambem", "aviso_por_cancelar"),
    ),
    Pergunta(
        "cancelar_a_encomenda",
        efeito=True,
        textos=("confirmar", "confirmar_por_aceitar", "confirmar_paga", "continua_outro", "cancelar_por_confirmar"),
    ),
    # KAM-403. Tambem a escreve o aviso do pagamento que nao fechou (`eventos/handlers.py`).
    Pergunta("pagamento_por_concluir", efeito=True),
    # KAM-407. Uma opcao so: mostra-se, e so o toque a escolhe.
    Pergunta("comprovativo", efeito=True),
    # KAM-398. Tambem a escreve o aviso de que o pedido expirou (`eventos/handlers.py`).
    Pergunta("refazer_pedido"),
    # KAM-406. Sai do aviso da loja (`tls/preparacao.py`) e da consulta do pedido.
    Pergunta("artigo_em_falta", efeito=True),
    # KAM-408. Sai do aviso da entrega que falhou (`tls/saida_da_encomenda.py`) e da consulta do pedido.
    Pergunta("nova_entrega", efeito=True),
    # KAM-675. Sai do aviso da entrega feita (`tls/saida_da_encomenda.py`) e da consulta do pedido.
    Pergunta("recebeu", efeito=True),
    # KAM-411. Sai do aviso da mudanca que a loja propos (`tls/correccao.py`) e da consulta do pedido.
    Pergunta("correccao_da_encomenda", efeito=True),
    # As de texto livre.
    Pergunta(
        "pesquisa",
        TEXTO,
        "o que o cliente procura é dele, e o catálogo inteiro não cabe numa lista",
        textos=(
            "boas_vindas",
            "qual_artigo",
            "pesquisa_expirou",
            "vazio",
            "MSG_NAO_ENTENDI",
            "MSG_CANCELADO",
            "so_havia_carrinho",
            "fica_como_esta",
            "MSG_DIGA_O_QUE_PROCURA",
            "CONTINUAR_A_COMPRAR",
            "STALE_CONFIRMATION",
            "PEDIDO_JA_REGISTADO",
            "TERMO_AMBIGUO",
            "TERMO_DESCONHECIDO",
            "compra_por_repetir",
            "faltam_artigos",
            "por_refazer",
            "comprar",
            "procurar",
            "procurar_com_dica",
            "sem_categorias",
            "dica",
            # KAM-583. A quem se despede.
            "de_nada",
            "esta_bem",
            "por_registar",
        ),
    ),
    Pergunta(
        "morada",
        TEXTO,
        "a rua e o ponto de referência são de cada cliente; o botão da localização é da Meta e sai à parte",
        textos=(
            "referencia",
            "escreva_o_bairro",
            "pin_antes_da_zona",
            "pin_por_ler",
            "morada_por_repetir",
            "morada_antes_da_zona",
            "morada_guardada",
            "outro_pedido",
        ),
    ),
    Pergunta("valor", TEXTO, "um preço em kwanzas é um número livre", textos=("MOEDA_ESTRANGEIRA",)),
    Pergunta(
        "referencia_do_pedido",
        TEXTO,
        "o número vem da mensagem do pedido; com a consulta ligada, escolhe-se numa lista",
        textos=("REFERENCIA_EM_FALTA", "PAGAMENTO_QUAL_PEDIDO", "pedido_nao_encontrado"),
    ),
    Pergunta(
        "dados_do_cliente",
        TEXTO,
        "o nome e o NIF são de cada cliente, e não há opções a mostrar",
        textos=(
            "nome",
            "nif",
            "nome_invalido",
            "nif_invalido",
            "nome_duvida",
            "nome_falta",
            "duvida",
            "falha",
            "completos_sem_carrinho",
            "outra_mensagem",
            "observacoes_a_rever",
        ),
    ),
    # KAM-576.
    Pergunta(
        "copia_dos_dados",
        TEXTO,
        "a cópia pede-se por escrito, e o endereço dela vai no próprio texto",
        textos=("copia", "copia_antes"),
    ),
    # KAM-398.
    Pergunta(
        "ver_os_pedidos",
        TEXTO,
        "a frase abre a lista dos pedidos, e o pedido de que se fala já não tem o que se escolher",
        textos=("ja_refeito", "ainda_conta", "outros_por_pagar"),
    ),
    Pergunta(
        "nota_de_voz",
        TEXTO,
        "pede-se por escrito o que a nota de voz ou a imagem dizia",
        textos=("MSG_REPETIR", "MSG_SO_TEXTO", "MSG_SO_TEXTO_POR_PAGAR"),
    ),
)
PERGUNTAS: Final = {p.nome: p for p in _DECLARADAS}

#: De que pergunta e um id, pelo prefixo. O mais comprido decide.
_DO_ID: Final = {
    "opt:": "resultados",
    "var:": "resultados",
    "cat:": "categorias",
    "mais:": "ver_mais",
    "art:": "artigo",
    "img:": "imagem",
    "qty:": "quantidades",
    "cart:qtd:": "quantidades",
    "cart:mais": "carrinho_mudar",
    "cart:mudar:": "confirmar",
    "cart:alterar:": "carrinho_alterar",
    "cart:remover:": "carrinho_remover",
    "cart:ver:": "tirar_ou_manter",
    "cart:ficar:": "ficar_ou_juntar",
    "cart:somar:": "ficar_ou_juntar",
    "cart:abrir:": "ver_o_carrinho",
    "cart:seguir:": "sugestao",
    "cart:rever:": "confirmar",
    "cart:nome:": "alterar_o_pedido",
    "cart:ponto:": "alterar_o_pedido",
    "ponto:": "ponto",
    "modo:": "modalidade",
    "zona:": "zona",
    "bairro:": "bairro",
    "meio:": "meio",
    "forma:": "mudar_de_meio",
    "cart:retomar:": "lembrete_do_carrinho",
    "cart:largar:": "lembrete_do_carrinho",
    "dados:numero:": "numero_do_cliente",
    "dados:saltar:": "dado_opcional",
    "dados:apagar:": "apagar_dados",
    "confirm:": "confirmar",
    "confirm:orc_": "orcamento",
    "cancelar": "confirmar",
    "aceitar_orcamento:": "aceitar_orcamento",
    "falar_com_humano": "colega",
    "menu:": "menu",
    "menu:ver": "retoma",
    "enc:": "pedidos",
    "pago:": "pedido_pago",
    "pagar:": "pedido_accoes",
    "refazer:": "refazer_pedido",
    "tentar:": "pagamento_por_concluir",
    "resto:": "pagamento_por_concluir",
    "outro:": "pagamento_por_concluir",
    "falta:": "artigo_em_falta",
    "dia:": "nova_entrega",
    "recebi:": "recebeu",
    "corr:": "correccao_da_encomenda",
    "desistir:": "qual_cancelar",
    "desistir:sim:": "cancelar_a_encomenda",
    "desistir:nao:": "cancelar_a_encomenda",
    "comprovativo:": "comprovativo",
}

#: O que aconteceu a uma pergunta. «Sem resposta» e a diferenca entre as apresentadas e as
#: outras: quem nao responde nao faz turno nenhum.
COMO: Final = (
    "apresentada",
    "toque",
    "escrito",
    "modelo",
    "ambigua",
    "prazo",
    "sem_correspondencia",
)


def pergunta_do_id(identificador: str) -> str | None:
    if identificador.startswith(("cart:alterar:", "cart:remover:")) and identificador.count(":") == 2:
        return "carrinho_mudar"  # sem o indice da linha: e a opcao que abre a lista
    if identificador.startswith("var:") and identificador.count(":") > 1:
        return "variante"  # KAM-389: `var:{sku}:{eixo}:{valor}`; o `var:{sku}` antigo e um artigo
    casam = [p for p in _DO_ID if identificador.startswith(p)]
    return _DO_ID[max(casam, key=len)] if casam else None


def pergunta_dos_ids(ids: Sequence[str]) -> str | None:
    """A pergunta de uma mensagem, pela primeira opcao que nao e saida."""
    if any(i in ("cart:mais",) for i in ids):
        return "carrinho_mudar"
    if any(i.startswith(PREFIXO_DE_MANTER) for i in ids):
        return "tirar_ou_manter"  # o «Tirar» ao lado leva o id de uma linha da lista
    if any(i.startswith(PREFIXO_DE_SEGUIR) for i in ids):
        return "sugestao"  # as linhas de cima sao artigos, como as de uma pesquisa
    if OPCAO_VER_O_MENU in ids:
        return "retoma"  # KAM-383: antes dele vem o botao do pedido, ou o do carrinho
    proprias = [i for i in ids if not i.startswith(SAIDAS)] or list(ids)
    if proprias and proprias[0].startswith(PREFIXO_DE_MUDAR):
        return "alterar_o_pedido"  # no resumo vem depois do «Confirmar» (KAM-398)
    return pergunta_do_id(proprias[0]) if proprias else None


def contar(deps: Dependencias, estado: Mapping[str, Any], pergunta: str | None, como: str) -> None:
    """Uma pergunta apresentada ou respondida, por loja no registo e no total na metrica.

    Sem texto do cliente: so o nome da pergunta e o que aconteceu. A loja vai no registo e nao
    na etiqueta, que nao leva identificador nenhum (`metricas.py`).
    """
    if pergunta is None or not deps.tradutor:
        return
    if deps.metricas is not None:
        deps.metricas.contar(metricas_mod.METRICA_ESCOLHAS, f"{pergunta}_{como}")
    if deps.registar_escolha is not None:
        deps.registar_escolha(str(estado["tenant_id"]), f"{pergunta}_{como}")


def perguntar(nome: str, *, saidas: Sequence[str] = (), **opcoes: Any) -> dict[str, Any]:
    """O bloco de uma pergunta declarada. As `opcoes` sao os `ids`, ou o conjunto de uma lista.

    So valores simples: o bloco vai no `draft`, e o `draft` no *checkpoint*.
    """
    declarada = PERGUNTAS[nome]
    return {
        "type": "pergunta",
        "pergunta": nome,
        "forma": declarada.forma,
        "efeito": declarada.efeito,
        "saidas": tuple(saidas),
        **opcoes,
    }


async def opcoes_abertas(deps: Dependencias, estado: Mapping[str, Any]) -> Aberta | None:
    """As opcoes da ultima pergunta que chegou ao cliente e **ainda esta por responder**, ou `None`.

    KAM-598. Depois de «onde fica a loja?» a ultima mensagem com opcoes podia ser a lista dos bairros, com o
    bairro ja escolhido: «o segundo» trocava-o calado, e a lista voltava como se faltasse.
    """
    aberta = await ultimas_opcoes(deps, estado)
    if aberta is None or not deps.entrega:
        return aberta
    from .entrega import ja_respondida  # o `entrega.py` importa este modulo

    return None if ja_respondida(estado, aberta) else aberta


async def ultimas_opcoes(deps: Dependencias, estado: Mapping[str, Any]) -> Aberta | None:
    """As da ultima mensagem que as trazia, respondida ou nao.

    Um turno com uma foto nao responde a pergunta nenhuma. **Uma leitura que falha nao tira o turno**: segue sem elas, como antes do tradutor.
    """
    if not deps.tradutor or deps.opcoes_abertas is None:
        return None
    if estado.get("input_kind") not in ("text", "audio", "interactive"):
        return None
    import asyncio

    try:
        return await asyncio.to_thread(deps.opcoes_abertas, dict(estado))
    except Exception:  # noqa: BLE001 — sem as opcoes, a frase segue o caminho de sempre
        return None
