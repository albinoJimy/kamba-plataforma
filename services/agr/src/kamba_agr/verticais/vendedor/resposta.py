"""O no `compose`: junta os *facts* do turno numa resposta."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from ...aprovacao_da_loja import TEXTOS_AO_CLIENTE as TEXTOS_DA_APROVACAO
from ...encomenda_expirada import EXPIRADA
from ...pagamento_por_concluir import TEXTOS_EM_CURSO, TEXTOS_NA_CONSULTA
from ...saida import (
    BAIRRO_OUTRO,
    MORADA_CERTA,
    MORADA_OUTRA,
    MODO_DE_ENTREGA,
    MODO_DE_LEVANTAMENTO,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_MAIS,
    PREFIXO_DE_MANTER,
    PREFIXO_DE_MUDAR,
    PREFIXO_DE_REFAZER,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DE_REVER,
    PREFIXO_DE_TIRAR,
    PREFIXO_DE_FICAR,
    PREFIXO_DE_SOMAR,
    PREFIXO_DO_COMPROVATIVO,
    PREFIXO_DA_FORMA,
    PREFIXO_DO_MEIO,
    ZONA_MAIS,
    ZONA_OUTRA,
)
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from ...tls.entrega import ENTREGA, LEVANTAMENTO
from ...tls.erros import OUT_OF_STOCK, PRICE_CHANGED, UPSTREAM_DOWN, UPSTREAM_TIMEOUT
from ...tls.preparacao import PRONTA, TEXTOS_DA_PREPARACAO, ainda_prepara
from ...validador.render import MAXIMO_DE_LINHAS, QUANTIDADES_SEM_NUMERO, sku_cabe_no_id
from .ajuda import ajuda_do_turno, anuncia_os_resultados, frase_das_categorias, lista_da_ajuda
from .antes_do_resumo import ja_se_confirma
from .apoio import Dependencias, _oferta_crua
from .arestas import (
    ALTERAR_O_PEDIDO,
    PEDIDO_JA_REGISTADO,
    PEDIDO_REFEITO,
    ALTERAR_QUAL,
    AVISOS_DO_LEVANTAMENTO,
    CARRINHO_POR_ACTUALIZAR,
    CARRINHO_VAZIO,
    COMPRA_POR_REPETIR,
    DADOS_COMPLETOS,
    DADOS_EM_FALTA,
    ENTREGA_POR_LER,
    FORA_DAS_ZONAS,
    MUDAR_O_QUE,
    MEIO_INDISPONIVEL,
    MEIO_POR_ESCOLHER,
    PAGAMENTO_DECLARADO,
    PAGAMENTO_JA_PAGO,
    PEDIDO_DECLARADO,
    PONTO_POR_LER,
    PONTO_SEM_STOCK,
    QUANTIDADE_EM_FALTA,
    REMOVER_QUAL,
    STALE_CONFIRMATION,
    TIRAR_OU_MANTER,
    FICAR_OU_JUNTAR,
)
from .carrinho import _PERGUNTAS_DA_QUANTIDADE
from .encomendas import frase_da_entrega, frase_do_estado, tem_comprovativo
from .escolha import sem_numero_que_dizer
from .ficha import linhas_da_ficha, perguntar_pelo_artigo, ver_detalhes
from .identificacao import blocos_da_pergunta, notas_do_turno, vai_com_o_carrinho
from .entrega import (
    BAIRRO,
    BAIRROS_NA_LISTA,
    MODALIDADE,
    POR_GUARDAR,
    A_CONFIRMAR,
    REFERENCIA,
    ZONA,
    ZONAS_POR_PAGINA,
    entrega_em_falta,
    id_do_bairro,
)
from .leitura import oferece_um_colega
from .linhas import AVISO_DO_PONTO, _da_para_mudar_a_entrega
from .meios import meios_do_carrinho
from .orcamento import _modulo_activo_ou_nao, _oferta_de_orcamento
from .perguntas import perguntar
from .sugestoes import blocos_da_sugestao, carrinho_a_que_voltar, sugeridos_no_turno
from .variantes import blocos_da_variante, pergunta_do_turno, quer_a_quantidade
from .textos import (
    BOTAO_CANCELAR,
    BOTAO_HUMANO,
    FRASE_COM_O_CARRINHO,
    FRASE_SEM_O_BOTAO,
    FRASE_DO_AVISO,
    FRASE_DO_ESTADO,
    MEIO_POR_EXTENSO,
    MSG_NAO_ENTENDI,
    MSG_ORCAMENTO_OFERTA,
    MSG_PEDIDO_REGISTADO,
    TEXTOS_DAS_ESCOLHAS,
    TEXTOS_DA_AJUDA,
    TEXTOS_DA_CONSULTA,
    TEXTOS_DA_ENTREGA,
    TEXTOS_DA_JORNADA,
    TEXTOS_DA_REVISAO,
    TEXTOS_DO_CARRINHO,
    TEXTOS_DO_REGISTO,
    TEXTOS_DOS_ASSUNTOS,
    TEXTOS_DOS_MEIOS,
    TEXTOS_DO_LEVANTAMENTO,
)

#: Um digito, para as guardas que precisam de saber se um texto leva numeros.
_DIGITO: Final = re.compile(r"\d")


def _mostrar_de(oferta: Mapping[str, str], facts: Sequence[Any]) -> list[str]:
    """Que campos de um `item` se podem mostrar, **dados os *facts* que ha**.

    O `renderizar` levanta se o bloco pedir `price` e nao houver *fact* `price`
    para aquele `sku`. Pedir sempre os tres era mandar o `compose` produzir um
    bloco invalido sempre que o `tools_read` nao tivesse corrido — e o turno
    acabava em *handoff* por um defeito nosso.
    """
    mostrar = ["name"]
    sku = oferta["sku"]
    tem = {(f.kind, f.sku) for f in facts}
    if oferta.get("preco_tipo") == "sob_consulta" or ("price", sku) in tem:
        mostrar.append("price")
    # KAM-426: so ha *fact* `qty` numa linha de carrinho, e o resumo di-la sempre: e a
    # unica barreira contra uma quantidade mal lida.
    if ("qty", sku) in tem:
        mostrar.append("qty")
    # KAM-358 («Esconder os dois», fundador, 2026-12-15): o stock so se mostra
    # quando falta, e sai «sem stock», sem numero.
    # Num `sob_consulta` nao: o caminho dele e o orcamento, e nao o stock.
    if oferta.get("preco_tipo") != "sob_consulta" and any(
        f.kind == "stock" and f.sku == sku and f.value == 0 for f in facts
    ):
        mostrar.append("stock")
    return mostrar


def _alterar(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """O id do «Alterar» do carrinho a vista, ou `None`: sem as varias linhas ninguem trata esse toque."""
    carrinho = estado.get("cart")
    if not deps.varias_linhas or not isinstance(carrinho, Mapping) or not carrinho.get("cart_id"):
        return None
    return f"{PREFIXO_DE_REVER if deps.revisao else PREFIXO_DE_MUDAR}{carrinho['cart_id']}"


def compose(deps: Dependencias):
    """Linha 28: os blocos. **Nenhum numero em prosa** (ADR-007, DoD)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        facts = tuple(estado.get("facts") or ())
        ofertas = tuple(estado.get("ofertas") or ())
        avisos = tuple(estado.get("avisos") or ())
        rascunho = estado.get("draft") or {}
        if DADOS_EM_FALTA in avisos and not vai_com_o_carrinho(estado):
            # KAM-394. Uma pergunta de cada vez, sem o carrinho: ele volta quando acabarem.
            return {"draft": dict(rascunho, blocos=blocos_da_pergunta(estado, mudar=_alterar(deps, estado)))}
        blocos: list[dict[str, Any]] = (
            notas_do_turno(estado) if DADOS_COMPLETOS in avisos else []
        )
        carrinho = estado.get("cart")
        # KAM-387: o que se oferece em vez do que falta, por baixo dele.
        ajuda = ajuda_do_turno(estado)
        alternativas = ajuda.get("alternativas") or ()
        # KAM-413: o que se sugere vai na lista do fim, e nao entre as linhas do carrinho.
        sugeridos = sugeridos_no_turno(estado)
        do_pedido = tuple(o for o in ofertas if o["sku"] not in (*alternativas, *sugeridos))
        # **O `total` so se cita se o *fact* dele for deste turno.** O carrinho
        # sobrevive ao turno (tem de: o fluxo de dois turnos depende disso) e os
        # *facts* **nao** (§5.3: «so deste turno»), pelo que um `total` do turno
        # anterior nao tem *fact* para citar — e o `renderizar` levanta, com
        # razao. Citar um valor sem *fact* era precisamente o que o ADR-007
        # proibe, e e a linha «facts obsoletos entre turnos» do §9.2: quem o
        # quiser mostrar outra vez revalida no backend e ganha um *fact* novo.
        tem_o_total = isinstance(carrinho, Mapping) and any(
            f.kind == "total" and f.fact_id == carrinho.get("total_fact_id")
            for f in facts
        )
        # KAM-290. O carrinho mostra-se com o botao dele, e e isso que decide a
        # frase do aviso: a que o promete so sai no turno que o mostra.
        em_espera = tem_o_total and estado.get("stage") == "awaiting_confirm"
        # KAM-400: sem forma de pagar tambem nao ha «Confirmar».
        meios = meios_do_carrinho(deps, carrinho)
        # KAM-682: um pedido que passa o valor maximo diz-se antes de perguntar mais alguma coisa.
        maximo = carrinho.get("acima_do_maximo") if em_espera else None
        por_entregar = entrega_em_falta(deps, carrinho) if em_espera and not (sugeridos or maximo) else None
        # KAM-673: o que falta saber do cliente pergunta-se no lugar do botao.
        por_dizer = DADOS_EM_FALTA in avisos
        com_o_botao = ja_se_confirma(deps, estado) and not por_dizer
        # KAM-397: a morada, o horario e o contacto que as tools deste turno leram. Quando falta o
        # ponto, sao o detalhe das opcoes, e nao linhas.
        linhas_da_loja = [f.fact_id for f in facts if f.kind == "store_line" and f.sku is None]
        # KAM-398: o subtotal, a taxa e as condicoes tem lugar proprio no resumo.
        valores, condicoes = (
            [i for i in linhas_da_loja if tem_o_total and i in (carrinho.get(parte) or ())]
            for parte in ("valores", "condicoes")
        )
        da_loja = [i for i in linhas_da_loja if i not in (*valores, *condicoes, (maximo or {}).get("linha"))]
        # KAM-392: so um turno do carrinho de varias linhas o traz.
        varias = estado.get("carrinho_do_turno")
        # KAM-395: o que a loja oferece. O preco de cada zona sai na lista, e nao nas linhas.
        entrega = (varias or {}).get("entrega") or {}
        das_zonas = {z["fact_id"] for z in entrega.get("zonas", ())}
        da_loja = [i for i in da_loja if i not in das_zonas]
        so_a_pergunta = bool(entrega.get("so_a_pergunta")) and por_entregar is not None
        escolha = (varias or {}).get("escolha")

        # O meio pergunta-se depois do «Confirmar»; e outra vez, com o carrinho a vista, se o
        # escolhido deixou de servir e mais nada mudou.
        perguntar_o_meio = len(meios or ()) > 1 and (
            MEIO_POR_ESCOLHER in avisos
            or (
                MEIO_INDISPONIVEL in avisos
                and com_o_botao
                and PRICE_CHANGED not in avisos
                and not (varias or {}).get("recusadas")
            )
        )

        for aviso in avisos:
            if aviso in (MEIO_POR_ESCOLHER, DADOS_EM_FALTA):
                continue  # sai junto das opcoes, e a pergunta por baixo do carrinho
            if aviso == ENTREGA_POR_LER and por_entregar == POR_GUARDAR:
                continue  # e o que falta, e diz-se no fim
            if aviso in _PERGUNTAS_DA_QUANTIDADE:
                continue  # a pergunta vem depois do artigo de que fala
            if varias is not None and aviso in (
                CARRINHO_VAZIO,
                COMPRA_POR_REPETIR,
                TIRAR_OU_MANTER,
                FICAR_OU_JUNTAR,
            ):
                continue  # a consequencia vem depois dos artigos que a explicam
            if aviso == STALE_CONFIRMATION and (CARRINHO_POR_ACTUALIZAR in avisos or PEDIDO_JA_REGISTADO in avisos):
                continue  # «diga-me o que procura» e «ficou como estava» contradiziam-se
            if em_espera and not com_o_botao and not por_dizer and aviso in (*AVISOS_DO_LEVANTAMENTO, STALE_CONFIRMATION):
                continue  # o que falta vem depois do carrinho de que fala
            if aviso == PAGAMENTO_DECLARADO and any(f.fact_id == PEDIDO_DECLARADO for f in facts):
                blocos.append({"type": "encomenda", "fact_id": PEDIDO_DECLARADO})  # KAM-584
            # KAM-673: com a pergunta ha carrinho e ainda nao ha botao, e as outras frases mandam la.
            frase = (FRASE_COM_O_CARRINHO if com_o_botao else FRASE_SEM_O_BOTAO if por_dizer else {}).get(aviso)
            if aviso == PRICE_CHANGED and PEDIDO_REFEITO in avisos:
                frase = TEXTOS_DA_REVISAO["preco_do_refeito"]
            blocos.append({"type": "text", "text": frase or FRASE_DO_AVISO[aviso]})

        if com_o_botao and deps.revisao and deps.dados_do_cliente is not None:
            blocos.append({"type": "text", "text": TEXTOS_DA_REVISAO["linha_do_nome"]})
        if varias is not None:
            if not so_a_pergunta:
                blocos.extend(_linhas_do_carrinho(varias, do_pedido, avisos, facts))
            for aviso in (CARRINHO_VAZIO, TIRAR_OU_MANTER, FICAR_OU_JUNTAR):
                if aviso in avisos:
                    blocos.append({"type": "text", "text": FRASE_DO_AVISO[aviso]})
        if varias is None and not tem_o_total and anuncia_os_resultados(deps, estado, ofertas, avisos):
            blocos.append({"type": "text", "text": TEXTOS_DA_AJUDA["resultados"]})

        def artigo(oferta: Mapping[str, Any]) -> dict[str, Any]:
            return {"type": "item", "sku": oferta["sku"], "show": _mostrar_de(oferta, facts)}

        if varias is None:
            blocos.extend(artigo(o) for o in do_pedido)
        if ajuda and not tem_o_total:
            if alternativas:
                blocos.append({"type": "text", "text": TEXTOS_DA_AJUDA["alternativas"]})
                blocos.extend(artigo(o) for o in ofertas if o["sku"] in alternativas)
            else:
                blocos.append({"type": "text", "text": frase_das_categorias(ofertas)})
            blocos.append(lista_da_ajuda(ajuda))
        # KAM-389: o eixo por escolher, por baixo do produto, ou a combinacao ja completa.
        variante = pergunta_do_turno(estado)
        por_escolher = bool(variante) and not variante.get("completa")
        if variante and not tem_o_total:
            da_variante, escritas = blocos_da_variante(variante)
            blocos.extend(da_variante)
            facts = (*(f for f in facts if f.fact_id not in {e.fact_id for e in escritas}), *escritas)
        for aviso in (a for a in avisos if a in _PERGUNTAS_DA_QUANTIDADE):
            da_lista = deps.tradutor and escolha is not None and aviso == QUANTIDADE_EM_FALTA
            blocos.append(
                {
                    "type": "text",
                    "text": _quantas(
                        facts,
                        escolha["sku"],
                        "quantas_do_artigo",
                        degradado=bool(estado.get("degradado")),
                        fixa=bool(escolha.get("stock_por_confirmar")),
                    )
                    if da_lista
                    else FRASE_DO_AVISO[aviso],
                }
            )
            if escolha is not None:
                continue  # a lista de quantidades sai em baixo, e uma mensagem leva uma accao
            # A saida de quem nao consegue dizer o numero, ou quer mais do que o tecto (I1).
            blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
        # KAM-357: a imagem do artigo, so quando e o unico mostrado e fora do
        # carrinho. A Meta leva uma imagem por mensagem, e a de um entre tres
        # mostrava um artigo como se fosse os outros. Sem `media_ref` nao ha
        # bloco, e a resposta sai so com texto.
        # KAM-362: e so ao lado do preco: com a loja em baixo, o artigo sai pelo nome.
        em_baixo = {UPSTREAM_DOWN, UPSTREAM_TIMEOUT} & set(avisos)
        com_foto = deps.fotos is not None and len(ofertas) == 1 and ofertas[0].get("media_ref")
        if com_foto and not tem_o_total and not em_baixo:
            blocos.append({"type": "media", "sku": ofertas[0]["sku"]})
        blocos.extend(linhas_da_ficha(estado, facts))

        if tem_o_total:
            if valores and (not so_a_pergunta or por_entregar in (BAIRRO, REFERENCIA)):
                # A meio das perguntas da entrega, so a taxa da zona; no resumo, tambem o subtotal.
                blocos.append(
                    {"type": "linhas_da_loja", "fact_ids": valores[-1:] if so_a_pergunta else valores}
                )
            if not so_a_pergunta:
                blocos.append({"type": "total", "fact_id": carrinho["total_fact_id"]})
            if sugeridos:
                # O que falta para confirmar vem no passo seguinte: uma mensagem leva uma accao.
                blocos.extend(blocos_da_sugestao(sugeridos, str(carrinho["cart_id"])))
            elif maximo:
                blocos.extend(_passa_o_maximo(deps, estado, carrinho))
            elif por_entregar is not None:
                blocos.extend(_o_que_falta_da_entrega(por_entregar, carrinho, entrega, avisos))
            elif por_dizer:
                if da_loja:
                    blocos.append({"type": "linhas_da_loja", "fact_ids": da_loja})
                blocos.extend(blocos_da_pergunta(estado, mudar=_alterar(deps, estado)))
            elif em_espera and not com_o_botao:
                if carrinho.get("ponto_em_falta"):
                    blocos.extend(_o_que_falta_do_ponto(deps, estado, carrinho))
                else:
                    blocos.append({"type": "text", "text": TEXTOS_DOS_MEIOS["sem_meios"]})
                    blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
            elif da_loja:
                blocos.append({"type": "linhas_da_loja", "fact_ids": da_loja})
            elif com_o_botao and deps.revisao and not valores:
                blocos.append({"type": "text", "text": TEXTOS_DA_REVISAO["na_loja"]})
            elif com_o_botao and entrega and not valores:
                blocos.append({"type": "text", "text": TEXTOS_DA_ENTREGA["so_levantamento"]})
            if com_o_botao and entrega and carrinho["entrega"].get("modo") == ENTREGA:
                if deps.revisao:
                    blocos.append({"type": "text", "text": TEXTOS_DA_REVISAO["linha_da_morada"]})
                blocos.append({"type": "text", "text": TEXTOS_DA_ENTREGA["morada_guardada"]})
            if com_o_botao and len(meios or ()) == 1:
                unico = MEIO_POR_EXTENSO[meios[0]]
                blocos.append(
                    {"type": "text", "text": TEXTOS_DOS_MEIOS["unico"].format(meio=unico)}
                )
            if com_o_botao and deps.revisao:
                if condicoes:
                    blocos.append({"type": "linhas_da_loja", "fact_ids": condicoes})
                # KAM-480: a porta, em numerario, desistir custa a viagem. Com varios meios ainda nao se
                # sabe qual e, e basta que um deles seja esse para nao prometer que nao ha custos.
                a_porta = (carrinho.get("entrega") or {}).get("modo") == ENTREGA and "numerario_entrega" in (meios or ())
                desistir = "desistir_na_entrega" if a_porta else "desistir"
                blocos.append({"type": "text", "text": TEXTOS_DA_REVISAO[desistir]})
            if com_o_botao and not perguntar_o_meio:
                confirmar = f"{PREFIXO_DE_CONFIRMACAO}{carrinho['cart_id']}"
                # KAM-392: com varias linhas o «Falar com um colega» vai na lista que o «Mudar
                # carrinho» abre. A Meta leva tres botoes, e o «Confirmar» fica a vista.
                # KAM-398: com a revisao, o «Alterar» abre a lista de tudo o que se muda.
                prefixo = PREFIXO_DE_REVER if deps.revisao else PREFIXO_DE_MUDAR
                mudar = f"{prefixo}{carrinho['cart_id']}"
                blocos.append(
                    perguntar("confirmar", ids=(confirmar, BOTAO_CANCELAR), saidas=(BOTAO_HUMANO,))
                    if varias is None
                    else perguntar("confirmar", ids=(confirmar, mudar, BOTAO_CANCELAR))
                )

        if perguntar_o_meio:
            blocos.append({"type": "text", "text": FRASE_DO_AVISO[MEIO_POR_ESCOLHER]})
            ids = tuple(f"{PREFIXO_DO_MEIO}{m}:{carrinho['cart_id']}" for m in meios)
            blocos.append(perguntar("meio", ids=ids))

        if varias is not None and COMPRA_POR_REPETIR in avisos:
            blocos.append({"type": "text", "text": FRASE_DO_AVISO[COMPRA_POR_REPETIR]})
        if escolha is not None and escolha["opcoes"] == "tirar_ou_manter":
            tirar = f"{PREFIXO_DE_TIRAR}{escolha['cart_id']}:{escolha['linha']}"
            manter = f"{PREFIXO_DE_MANTER}{escolha['cart_id']}"
            blocos.append(perguntar("tirar_ou_manter", ids=(tirar, manter)))
        elif escolha is not None and escolha["opcoes"] == "ficar_ou_juntar":
            linha, n, total = (escolha[c] for c in ("linha", "n", "total"))
            ficar = f"{PREFIXO_DE_FICAR}{escolha['cart_id']}:{linha}:{n}"
            somar = f"{PREFIXO_DE_SOMAR}{escolha['cart_id']}:{linha}:{total}:{n}"
            blocos.append(perguntar("ficar_ou_juntar", ids=(ficar, somar)))
        elif escolha is not None and escolha["opcoes"] == "ponto":
            blocos.append(_que_ponto(escolha["pontos"]))
        elif escolha is not None:
            blocos.append(perguntar(_PERGUNTA_DO_CARRINHO[escolha["opcoes"]], **escolha))

        # **Do turno em que a encomenda se cria, e nao do estagio.** O
        # `awaiting_payment` atravessa turnos, pelo que a condicao anterior
        # repetia «O seu pedido ficou registado» em **todos** os turnos
        # seguintes — medido pela revisao adversarial (achado 12), com a frase a
        # sair numa pergunta sobre o horario da loja. E a mesma simetria do
        # `total`: so se cita o que este turno produziu.
        dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
        if isinstance(dados, Mapping) and dados.get("pedido_criado"):
            blocos.append({"type": "text", "text": await _frase_do_registo(deps, estado, dados)})
            if dados.get("diz_o_numero"):
                blocos.append({"type": "encomenda", "fact_id": dados["order_id"]})
            if dados.get("ficou_com"):
                meio = MEIO_POR_EXTENSO[dados["ficou_com"]]
                frase = TEXTOS_DOS_MEIOS["ficou_com"].format(meio=meio)
                blocos.append({"type": "text", "text": frase})
                forma = f"{PREFIXO_DA_FORMA}{dados['numero_publico']}"
                blocos.append(perguntar("pedido_accoes", ids=(forma,), saidas=(BOTAO_HUMANO,)))

        blocos.extend(_blocos_dos_dados(estado, sabe_se_entrega=deps.entrega and deps.moradas is not None))
        if isinstance(dados, Mapping) and dados.get("estado") == EXPIRADA and _pode_refazer(deps, dados):
            refazer = f"{PREFIXO_DE_REFAZER}{dados['numero_publico']}"
            blocos.append(perguntar("refazer_pedido", saidas=(refazer, BOTAO_HUMANO)))
        if (
            isinstance(dados, Mapping)
            and not dados.get("consulta")
            and dados.get("numero_publico")
            and tem_comprovativo(deps, str(dados.get("estado") or ""))
        ):
            # Um pedido ja entregue nao esta entre os por concluir: chega-se a ele pelo numero.
            blocos.append(_ver_o_comprovativo(dados["numero_publico"]))
        if (
            da_loja
            and not tem_o_total
            and not (escolha or {}).get("pontos")
            and not (isinstance(dados, Mapping) and dados.get("consulta"))
        ):
            # A confirmacao da encomenda, ou «onde fica a loja?».
            blocos.append({"type": "linhas_da_loja", "fact_ids": da_loja})

        delta: dict[str, Any] = {"facts": facts} if por_escolher else {}
        oferta = None if ajuda or variante else _oferta_de_orcamento(deps, estado, ofertas, blocos)
        if oferta is not None and await _modulo_activo_ou_nao(deps, estado):
            blocos.append({"type": "text", "text": MSG_ORCAMENTO_OFERTA})
            blocos.append(
                perguntar(
                    "orcamento",
                    ids=(
                        f"{PREFIXO_DE_CONFIRMACAO}{oferta['oferta']}",
                        *ver_detalhes(estado, ofertas[0]["sku"], facts),
                    ),
                    saidas=(BOTAO_HUMANO,),
                )
            )
            delta["orcamento_oferecido"] = oferta

        if deps.jornada:
            if (
                varias is None
                and not por_escolher
                and not {*_PERGUNTAS_DA_QUANTIDADE, OUT_OF_STOCK} & set(avisos)
            ):
                # KAM-426: com um destes, o `cart_build` ja guardou o artigo, com a
                # pergunta por responder.
                delta.update(
                    _jornada(
                        deps,
                        ofertas,
                        facts,
                        blocos,
                        tem_o_total,
                        estado=estado,
                        degradado=bool(estado.get("degradado")),
                    )
                )
            menos = (varias or {}).get("menos")
            if menos and (tem_o_total or not _tem_accao(blocos)):
                degradado = bool(estado.get("degradado"))
                blocos.extend(_menos_unidades(menos, facts, com_carrinho=tem_o_total, degradado=degradado))
            # Com a paginacao desligada, o `com_a_jornada` do `retrieve` ja
            # limpou uma continuacao velha antes de chegar aqui.
            cont = estado.get("paginacao")
            # KAM-386: uma compra que so mostra parecidos (`os_parecidos`) escolhe-se na mesma lista.
            e_pesquisa = estado.get("intent") in ("produto", "preco_stock") or (
                estado.get("intent") == "comprar" and varias is None and not tem_o_total
            )
            # Um `sku` que nao cabe num id (espaco, acento) tira a lista inteira:
            # uma linha que, tocada, nao resolve era um botao morto.
            if (
                e_pesquisa
                and len(ofertas) >= 2
                and not _tem_accao(blocos)
                and all(sku_cabe_no_id(o["sku"]) for o in ofertas)
            ):
                # KAM-375 (P13 *select-first*): dois ou mais resultados saem tambem
                # como lista seleccionavel, e o toque e o `opt:{sku}` que o
                # `classify` resolve sem modelo. O «ver mais» vai como ultima linha.
                # KAM-413: a sugestao que se repete leva o preco de agora e a saida dela.
                seguir = (estado.get("escolha_do_turno") or {}).get("seguir")
                lista = perguntar(
                    "sugestao" if seguir else "resultados",
                    opcoes="opt",
                    skus=[o["sku"] for o in ofertas],
                    saidas=(seguir,) if seguir else (),
                )
                if isinstance(cont, Mapping) and cont.get("cursor"):
                    lista["mais"] = cont["cursor"]
                blocos.append(lista)
            if (
                # So num turno de pesquisa (o `retrieve` corre so para estas duas),
                # e nao num de compra com uma continuacao velha ainda no checkpoint.
                e_pesquisa
                and isinstance(cont, Mapping)
                and cont.get("cursor")
                and ofertas
                and not _tem_accao(blocos)
            ):
                # KAM-356: o «ver mais» leva o cursor opaco da proxima pagina no
                # `id`. So quando ha pagina seguinte (o `retrieve` guardou o cursor)
                # e o turno ja mostra a lista e nao leva outros botoes (o carrinho).
                blocos.append(perguntar("ver_mais", saidas=(f"{PREFIXO_DE_MAIS}{cont['cursor']}",)))
            if isinstance(dados, Mapping) and bool(dados.get("pedido_criado")):
                # Com a encomenda feita, «quero comprar 1» ja nao e esse artigo.
                delta["ultima_oferta"] = None

        if not blocos:
            blocos.append({"type": "text", "text": MSG_NAO_ENTENDI})
        # KAM-341 (defeito 1): uma frase que oferece um colega leva o botao,
        # salvo se o turno ja leva botoes (o carrinho e a oferta ja trazem o
        # `falar_com_humano`).
        if not _tem_accao(blocos) and any(
            b["type"] == "text" and oferece_um_colega(b["text"]) for b in blocos
        ):
            blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
        # **Preserva o rascunho em vez de o substituir.** Um `dict` novo
        # apagava o `dados` que o `tools_info` e o `order_status` deixaram, e a
        # revisao adversarial mediu a consequencia na segunda passagem do ciclo
        # da linha 30 (achado 9): o `compose` perdia o que tinha para dizer e
        # produzia «Nao encontrei nada no catalogo» — um bloco que **passa** o
        # validador e **e enviado**, pelo que uma falha de citacao degradava
        # numa resposta errada e plausivel em vez de ir a *handoff*.
        delta["draft"] = dict(rascunho, blocos=tuple(blocos))
        if por_entregar == REFERENCIA and not _tem_accao(blocos):
            # KAM-395: o botao da localizacao e da Meta, e nao se junta a outros.
            delta["draft"]["pede_localizacao"] = True
        return delta

    return no


def _linhas_do_carrinho(
    varias: Mapping[str, Any],
    ofertas: Sequence[Mapping[str, str]],
    avisos: Sequence[str],
    facts: Sequence[Any],
) -> list[dict[str, Any]]:
    """Os artigos de um turno do carrinho de varias linhas (KAM-392).

    Primeiro o que nao se fez, com o nome do artigo e a frase; depois o que o carrinho leva.
    """
    blocos: list[dict[str, Any]] = []
    for recusada in varias.get("recusadas") or ():
        blocos.append({"type": "item", "sku": recusada["sku"], "show": ["name"]})
        blocos.append({"type": "text", "text": FRASE_DO_AVISO[recusada["aviso"]]})
    if {MUDAR_O_QUE, ALTERAR_O_PEDIDO, ALTERAR_QUAL, REMOVER_QUAL} & set(avisos):
        return blocos  # os artigos vao nas linhas da lista
    recusados = {r["sku"] for r in varias.get("recusadas") or ()}
    com = {(f.kind, f.sku) for f in facts}
    for oferta in ofertas:
        sku = oferta["sku"]
        if sku in recusados and ("qty", sku) not in com:
            continue
        mostrar = ["name", *(c for c in ("qty", "price") if (c, sku) in com)]
        if oferta.get("preco_tipo") == "sob_consulta":
            mostrar = ["name", "price"]  # «preço sob consulta»: e por isso que nao entrou
        blocos.append({"type": "item", "sku": sku, "show": mostrar})
    return blocos


def _o_que_falta_da_entrega(
    falta: str, carrinho: Mapping[str, Any], entrega: Mapping[str, Any], avisos: Sequence[str]
) -> list[dict[str, Any]]:
    """A pergunta seguinte da entrega (KAM-395): uma coisa de cada vez."""
    escolha = carrinho["entrega"]

    def texto(nome: str) -> dict[str, Any]:
        return {"type": "text", "text": TEXTOS_DA_ENTREGA[nome]}

    if falta == MODALIDADE:
        ids = (MODO_DE_LEVANTAMENTO, MODO_DE_ENTREGA)
        return [texto("qual_modalidade"), perguntar("modalidade", ids=ids, saidas=(BOTAO_HUMANO,))]
    if falta == ZONA and FORA_DAS_ZONAS in avisos:
        # O destino escrito a seguir continua a ser lido: o cliente pode dizer outro sitio.
        if LEVANTAMENTO in entrega.get("modalidades", ()):
            ids = (MODO_DE_LEVANTAMENTO,)
            return [texto("ou_levantar"), perguntar("fora_das_zonas", ids=ids, saidas=(BOTAO_HUMANO,))]
        return [texto("ou_um_colega"), perguntar("colega", saidas=(BOTAO_HUMANO,))]
    if falta == ZONA and entrega.get("zonas"):
        zonas = entrega["zonas"]
        # As zonas activas sao dez, no maximo: ha uma ou duas paginas.
        primeira = len(zonas) > ZONAS_POR_PAGINA and not entrega.get("pagina")
        pagina = zonas[:ZONAS_POR_PAGINA] if primeira or not entrega.get("pagina") else zonas[ZONAS_POR_PAGINA:]
        linhas = [{c: z[c] for c in ("id", "nome", "fact_id")} for z in pagina or zonas]
        saida = ZONA_MAIS if primeira else ZONA_OUTRA
        return [texto("qual_zona"), perguntar("zona", saidas=(saida,), opcoes="zona", zonas=linhas)]
    if falta == BAIRRO:
        bairros = tuple(escolha.get("bairros") or ())
        if not bairros or len(bairros) > BAIRROS_NA_LISTA or entrega.get("por_texto"):
            return [texto("escreva_o_bairro")]
        zona_id = str(escolha["zona_id"])
        linhas = [{"id": id_do_bairro(zona_id, b), "nome": b} for b in bairros]
        return [
            texto("qual_bairro"),
            perguntar("bairro", saidas=(BAIRRO_OUTRO,), opcoes="bairro", bairros=linhas),
        ]
    if falta == REFERENCIA:
        return [texto("referencia")]
    if falta == A_CONFIRMAR:
        return [texto("e_esta_a_morada"), perguntar("morada_certa", ids=(MORADA_CERTA, MORADA_OUTRA))]
    # A frase manda tocar em «Ver o carrinho», que torna a tentar.
    ids = (f"{PREFIXO_DE_ABRIR}{carrinho['cart_id']}",)
    return [texto("por_ler"), perguntar("ver_o_carrinho", ids=ids, saidas=(BOTAO_HUMANO,))]


def _o_que_falta_do_ponto(
    deps: Dependencias, estado: Mapping[str, Any], carrinho: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Porque e que este carrinho ainda nao se confirma, e a lista dos pontos se os ha (KAM-397)."""
    aviso = AVISO_DO_PONTO[carrinho["ponto_em_falta"]]
    pontos = tuple(carrinho.get("pontos") or ())
    if aviso == PONTO_SEM_STOCK and not pontos:
        # KAM-391. Levanta-se tudo no mesmo sitio: muda-se o carrinho, ou recebe-se em casa.
        entrega = _da_para_mudar_a_entrega(deps, estado)
        texto = "nenhum_com_tudo" if len(carrinho.get("linhas") or ()) > 1 else "nenhum_com_o_artigo"
        return [
            {"type": "text", "text": TEXTOS_DO_LEVANTAMENTO[texto]},
            perguntar("carrinho_mudar", opcoes="carrinho", cart_id=carrinho["cart_id"], **entrega),
        ]
    blocos: list[dict[str, Any]] = [{"type": "text", "text": FRASE_DO_AVISO[aviso]}]
    if pontos:
        blocos.append(_que_ponto(pontos))
    elif aviso == PONTO_POR_LER and carrinho.get("cart_id"):
        # KAM-471: a frase manda tocar em «Ver o carrinho», que torna a ler os pontos.
        ids = (f"{PREFIXO_DE_ABRIR}{carrinho['cart_id']}",)
        blocos.append(perguntar("ver_o_carrinho", ids=ids, saidas=(BOTAO_HUMANO,)))
    return blocos


def _passa_o_maximo(deps: Dependencias, estado: Mapping[str, Any], carrinho: Mapping[str, Any]) -> list[dict[str, Any]]:
    """KAM-682. Ate quanto pode ir um pedido, e como se muda este. Sem dizer porque: o limite nao e um defeito da loja."""
    quantas = [int(l["qty"]) for l in carrinho.get("linhas") or ()]
    # Antes de a escolher nao ha entrega que mudar.
    escolhida = (carrinho.get("entrega") or {}).get("modo")
    entrega = _da_para_mudar_a_entrega(deps, estado) if escolhida else {}
    if entrega and carrinho["acima_do_maximo"]["pela_entrega"]:
        texto = "entrega_passa_o_maximo"
    elif len(quantas) > 1:
        texto = "pedido_passa_o_maximo"
    else:
        texto = "unidades_passam_o_maximo" if sum(quantas) > 1 else "artigo_passa_o_maximo"
    return [
        {"type": "linhas_da_loja", "fact_ids": [carrinho["acima_do_maximo"]["linha"]]},
        {"type": "text", "text": TEXTOS_DO_CARRINHO[texto]},
        perguntar("carrinho_mudar", opcoes="carrinho", cart_id=carrinho["cart_id"], **entrega)
        if deps.varias_linhas
        else perguntar("colega", saidas=(BOTAO_HUMANO,)),
    ]


def _que_ponto(pontos: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # Dez pontos enchem a lista da Meta, e o colega fica de fora: escreve-se.
    colega = (BOTAO_HUMANO,) if len(pontos) < MAXIMO_DE_LINHAS else ()
    return perguntar("ponto", saidas=colega, opcoes="ponto", pontos=tuple(pontos))


def _pode_refazer(deps: Dependencias, dados: Mapping[str, Any]) -> bool:
    return deps.revisao and deps.encomendas_expiradas is not None and bool(dados.get("numero_publico"))


#: A pergunta de cada `escolha` que o `linhas.py` deixa.
_PERGUNTA_DO_CARRINHO: Final = {
    "carrinho": "carrinho_mudar",
    "rever": "alterar_o_pedido",
    "cart_alterar": "carrinho_alterar",
    "cart_remover": "carrinho_remover",
    "cart_qtd": "quantidades",
}


def _quantas(facts: Sequence[Any], sku: str, texto: str, *, degradado: bool, fixa: bool = False) -> str:
    """A frase por cima da lista de quantidades: so convida a escrever quem quer mais do que ela leva.

    A lista fixa de um artigo sem numero (KAM-679) convida sempre: a frase nao pode mudar com o que ha.
    Com o modelo em baixo nao convida: o texto livre recebe o menu.
    """
    ha_mais = fixa or any(
        f.kind == "stock" and f.sku == sku and (f.value or 0) > MAXIMO_DE_LINHAS for f in facts
    )
    return TEXTOS_DAS_ESCOLHAS[f"{texto}_ou_mais" if ha_mais and not degradado else texto]


def _menos_unidades(
    menos: Mapping[str, Any], facts: Sequence[Any], *, com_carrinho: bool, degradado: bool
) -> list[dict[str, Any]]:
    """KAM-679: pediu mais do que ha, e escolhe menos: a lista fixa oferece numeros que o COM recusa.

    Num `garantido` vai ate ao *fact*; nos outros, ate um abaixo do que ele pediu, que e o que ele ja
    sabe. Com o carrinho a vista a accao da mensagem e a dele, e o numero escreve-se.
    """
    sku, ate = menos["sku"], menos["ate"]
    if com_carrinho or not sku_cabe_no_id(sku):
        por_escrito = {"type": "text", "text": TEXTOS_DAS_ESCOLHAS["menos_por_escrito"]}
        return [] if degradado else [por_escrito]
    fixa = not any(f.kind == "stock" and f.sku == sku for f in facts)
    texto = _quantas(facts, sku, "menos_na_lista", degradado=degradado, fixa=fixa and ate > QUANTIDADES_SEM_NUMERO)
    lista = perguntar("quantidades", opcoes="qty", sku=sku, com_sku=True, stock_por_confirmar=True, ate=ate)
    return [{"type": "text", "text": texto}, lista]


def _jornada(
    deps: Dependencias,
    ofertas: tuple[Any, ...],
    facts: Sequence[Any],
    blocos: list[dict[str, Any]],
    tem_o_total: bool,
    *,
    estado: Mapping[str, Any] = MappingProxyType({}),
    degradado: bool = False,
) -> dict[str, Any]:
    """KAM-358: guarda o artigo mostrado e propoe o passo seguinte.

    So um artigo que pode ir a carrinho e «esse» para o turno seguinte: com dois
    ou mais, ou um `sob_consulta`, a lembranca larga-se; com nenhum fica (um turno
    sobre o horario nao apaga o artigo de ha pouco — a pesquisa sem resultado e
    que a larga, no `retrieve`). O passo seguinte so sai com esse artigo, com
    stock, sem carrinho e sem botoes no turno (achados 5 a 7 da revisao).
    """
    delta: dict[str, Any] = {}
    ajuda = ajuda_do_turno(estado)
    if ajuda:
        # KAM-387: «esse» e a unica alternativa, e nunca o que esta esgotado.
        ofertas = tuple(o for o in ofertas if o["sku"] in (ajuda.get("alternativas") or ()))
        delta["ultima_oferta"] = None
    unico = ofertas[0] if len(ofertas) == 1 else None
    if unico is not None and unico.get("preco_tipo") == "sob_consulta":
        unico = None
    if unico is not None:
        lembrada = _oferta_crua(unico)
        # A lembranca e `{sku, nome, preco_tipo, em}` (§3.31): a imagem nao volta
        # no turno do carrinho.
        lembrada.pop("media_ref", None)
        delta["ultima_oferta"] = dict(lembrada, em=deps.relogio())
    elif ofertas:
        delta["ultima_oferta"] = None
    com_stock = unico is not None and any(
        f.kind == "stock" and f.sku == unico["sku"] and (f.value or 0) > 0 for f in facts
    )
    # KAM-679: sem o numero que ha, a lista e fixa e nao o diz.
    sem_numero = deps.tradutor and unico is not None and sem_numero_que_dizer(facts, unico["sku"])
    com_lista = com_stock or sem_numero
    if (
        deps.fichas is not None
        and len(ofertas) == 1
        and sku_cabe_no_id(ofertas[0]["sku"])
        and not tem_o_total
        and not _tem_accao(blocos)
        # KAM-388: tocado o «Comprar», segue-se a lista de quantidades de sempre.
        and not (com_lista and quer_a_quantidade(estado))
        # Um preco que nao se leu diz-se com um colega, e nao com estes botoes.
        and not any(b["type"] == "text" and oferece_um_colega(b["text"]) for b in blocos)
    ):
        if unico is not None and not any(f.kind == "price" and f.sku == unico["sku"] for f in facts):
            blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
            return delta
        # Um stock que a loja confirma a mao nao traz *fact*, e compra-se na mesma.
        # Tocado o «Comprar», ja saiu a lista acima: ate ao stock, ou a fixa (KAM-679).
        esgotado = any(f.kind == "stock" and f.sku == ofertas[0]["sku"] and not f.value for f in facts)
        compravel = unico is not None and not esgotado
        voltar = carrinho_a_que_voltar(deps, estado, ofertas[0]["sku"])
        blocos.extend(perguntar_pelo_artigo(estado, ofertas[0], facts, compravel=compravel, carrinho=voltar))
        return delta
    if com_lista and not tem_o_total and not _tem_accao(blocos):
        # KAM-458: com o `sku` no id, uma lista antiga nao compra o artigo mostrado depois.
        com_sku = deps.tradutor and sku_cabe_no_id(unico["sku"])
        if deps.tradutor and not com_sku:
            # Um `sku` que nao cabe num id («CAM 01») nao se distingue numa lista: escreve-se.
            blocos.append({"type": "text", "text": TEXTOS_DA_JORNADA["passo_seguinte"]})
            return delta
        blocos.append(
            {
                "type": "text",
                "text": _quantas(facts, unico["sku"], "quantas_na_lista", degradado=degradado, fixa=sem_numero)
                if deps.tradutor
                else TEXTOS_DA_JORNADA["passo_seguinte"],
            }
        )
        # KAM-375 (P13 *select-first*): a quantidade escolhe-se numa lista, de
        # um ate ao *fact* `stock` (no maximo dez); o toque e o `qty:{n}`.
        fixa = {"stock_por_confirmar": True} if sem_numero else {}
        blocos.append(perguntar("quantidades", opcoes="qty", sku=unico["sku"], com_sku=com_sku, **fixa))
    return delta


def _tem_accao(blocos: Sequence[Mapping[str, Any]]) -> bool:
    """Se o turno ja leva botoes ou uma lista: a Meta manda uma accao interactiva por mensagem."""
    return any(b.get("type") in ("buttons", "lista", "pergunta") for b in blocos)


async def _frase_do_registo(
    deps: Dependencias, estado: Mapping[str, Any], dados: Mapping[str, Any]
) -> str:
    """O pedido registado: a frase das instrucoes so quando elas vem a seguir (KAM-361).

    Vem a seguir com a cobranca manual, a encomenda sem confirmacao do dono por
    fazer (com ela, o `pay` nao emite) e o total dentro dos dois tectos que o
    `emitirManual` aplica (o de confianca e o M-2). **Na duvida, a frase de sempre**: uma
    leitura que falha nao tira o turno, e anunciar instrucoes que nao vem era
    pior do que o texto antigo.
    """
    if dados.get("espera_pela_loja"):  # KAM-432: so se paga depois de ela aceitar
        return TEXTOS_DA_APROVACAO["registado"]
    porta = deps.pagamentos_manuais
    total = str(dados.get("total_minor", ""))
    if (
        not deps.pagamento_depois_do_registo
        or porta is None
        or dados.get("confirmacao_dono") != "nao_aplicavel"
        or not total.isdigit()
    ):
        return MSG_PEDIDO_REGISTADO
    try:
        # KAM-400: com o meio escolhido, a conta e a dele, e nao a do facilitador por ter prioridade.
        meio = dados.get("meio_pagamento")
        manual = meio != "multicaixa_express" and await porta.cobra_pela_manual(
            str(estado["tenant_id"]),
            int(total),
            escolhida=meio is not None,
            numerario=str(meio).startswith("numerario_"),
        )
    except Exception:  # noqa: BLE001 — a frase de sempre, e o turno segue
        return MSG_PEDIDO_REGISTADO
    return TEXTOS_DO_REGISTO["pedido_registado_manual"] if manual else MSG_PEDIDO_REGISTADO


def _blocos_da_consulta(consulta: Mapping[str, Any], estado: str) -> list[dict[str, Any]]:
    """Uma encomenda com os botoes do estado dela, ou a lista para escolher (KAM-409)."""
    if "linhas" in consulta:
        return [
            {"type": "text", "text": TEXTOS_DA_CONSULTA[consulta["texto"]]},
            perguntar(
                consulta["pergunta"],
                opcoes="pago" if consulta["pergunta"] == "pedido_pago" else "enc",
                linhas=consulta["linhas"],
                saidas=(BOTAO_HUMANO,),
            ),
        ]
    fact_id = consulta["encomenda"]
    blocos: list[dict[str, Any]] = [{"type": "encomenda", "fact_id": fact_id}]
    terminado = consulta.get("prazo_terminado")
    situacao = consulta.get("situacao")
    # Um pagamento por concluir diz-se pelo ponto em que esta, e nao pelo estado da encomenda.
    por_concluir = bool(consulta.get("botoes"))
    if terminado:
        frase = None
    elif consulta.get("espera_pela_loja"):  # KAM-432
        frase = TEXTOS_DA_APROVACAO["a_espera"]
    elif consulta.get("entregue"):  # KAM-408
        frase = frase_do_estado("entregue")
    elif por_concluir:
        frase = TEXTOS_NA_CONSULTA[situacao]
    else:
        frase = TEXTOS_EM_CURSO.get(situacao) or frase_do_estado(estado)
    if frase is not None:
        blocos.append({"type": "text", "text": frase})
    if consulta["com_total"]:
        blocos.append({"type": "total", "fact_id": fact_id})
    if consulta.get("com_parte"):
        blocos.append({"type": "total", "fact_id": f"{fact_id}#recebido", "rotulo": "Valor recebido"})
        if resto := consulta.get("rotulo_do_resto"):
            blocos.append({"type": "total", "fact_id": f"{fact_id}#falta", "rotulo": resto})
    if terminado:  # KAM-471: diz-se ja aqui, e nao depois de um toque que so podia recusar
        blocos.append({"type": "text", "text": TEXTOS_DA_CONSULTA["prazo_passou"]})
    preparacao = consulta.get("preparacao") or {}
    blocos.extend({"type": "text", "text": f} for f in preparacao.get("frases") or ())
    if preparacao.get("linhas"):
        blocos.append({"type": "linhas_da_loja", "fact_ids": list(preparacao["linhas"])})
    if preparacao.get("depois"):
        blocos.append({"type": "text", "text": preparacao["depois"]})
    if preparacao.get("ids"):
        # O artigo em falta (KAM-406) o novo dia (KAM-408) e a mudanca (KAM-411) decidem-se primeiro, e uma mensagem leva uma so pergunta.
        *ids, colega = preparacao["ids"]
        blocos.append(perguntar(preparacao.get("pergunta") or "artigo_em_falta", ids=tuple(ids), saidas=(colega,)))
    elif por_concluir:
        blocos.append(
            perguntar("pagamento_por_concluir", ids=consulta["botoes"], saidas=(BOTAO_HUMANO,))
        )
    elif consulta["por_pagar"]:
        ids = [f"{PREFIXO_DE_RETOMAR}{consulta['numero']}"]
        if consulta.get("muda_de_meio"):
            ids.append(f"{PREFIXO_DA_FORMA}{consulta['numero']}")
        blocos.append(perguntar("pedido_accoes", ids=tuple(ids), saidas=(BOTAO_HUMANO,)))
    elif consulta.get("comprovativo"):
        blocos.append(_ver_o_comprovativo(consulta["numero"]))
    else:
        blocos.append(perguntar("colega", saidas=(BOTAO_HUMANO,)))
    return blocos


def _ver_o_comprovativo(numero: str) -> dict[str, Any]:
    """KAM-407: o botao que volta a mostrar o comprovativo de um pedido pago."""
    return perguntar(
        "comprovativo", ids=(f"{PREFIXO_DO_COMPROVATIVO}{numero}",), saidas=(BOTAO_HUMANO,)
    )


def _blocos_dos_dados(estado: Mapping[str, Any], *, sabe_se_entrega: bool = False) -> list[dict[str, Any]]:
    """O que o `tools_info` e o `order_status` deixaram para o `compose` dizer.

    So o que **nao** tem digitos: o nome e a zona da loja, e a palavra do estado da
    encomenda. A morada, o horario e o contacto saem pelo bloco `linhas_da_loja`, de *facts*
    (KAM-397). Um Plus Code e a referencia de uma encomenda continuam sem bloco, e calam-se:
    mutilar o valor (tirar-lhe os digitos) era pior, porque parecia certo.
    """
    rascunho = estado.get("draft")
    dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
    if not isinstance(dados, Mapping):
        return []
    consulta = dados.get("consulta")
    if isinstance(consulta, Mapping):
        return _blocos_da_consulta(consulta, str(dados.get("estado") or ""))
    if (taxas := dados.get("taxas")) is not None:
        # KAM-583. As linhas com as taxas, ou onde se levanta, saem a seguir, de *facts*.
        frase_das_taxas = {
            "por_zona": TEXTOS_DOS_ASSUNTOS["taxas"],
            "por_ler": TEXTOS_DOS_ASSUNTOS["taxas_por_ler"],
        }.get(taxas, TEXTOS_DA_ENTREGA["nao_entrega" if sabe_se_entrega else "so_levantamento"])
        return [{"type": "text", "text": frase_das_taxas}]
    blocos: list[dict[str, Any]] = []
    for campo in ("nome", "zona"):
        valor = str(dados.get(campo) or "").strip()
        if valor and not _DIGITO.search(valor):
            blocos.append({"type": "text", "text": valor})
    # O estado da encomenda diz-se por frase, nunca pela palavra da base. Com o
    # `PAGAMENTO_JA_PAGO` a frase do aviso ja o diz: duas eram a mesma coisa.
    frase = FRASE_DO_ESTADO.get(str(dados.get("estado") or ""))
    if frase is not None and PAGAMENTO_JA_PAGO not in (estado.get("avisos") or ()):
        blocos.append({"type": "text", "text": frase})
    entrega = dados.get("entrega")
    preparacao = None if entrega else dados.get("preparacao")
    if entrega and (da_entrega := frase_da_entrega(str(entrega))) not in (None, frase):
        blocos.append({"type": "text", "text": da_entrega})
    if preparacao and ainda_prepara(str(dados.get("estado") or "")):
        # KAM-406. Aqui nao se leu onde se levanta: a de pronta manda perguntar a um colega.
        passo = "pronto" if preparacao == PRONTA else "em_preparacao"
        blocos.append({"type": "text", "text": TEXTOS_DA_PREPARACAO[passo]})
    return blocos
