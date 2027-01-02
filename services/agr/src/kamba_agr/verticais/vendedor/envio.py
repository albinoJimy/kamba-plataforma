"""Da resposta composta ao cliente: `validate`, `guard_out`, `send` e as respostas
de recurso (`unknown_reply`, `ask_repeat`, `safe_reply`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from ... import guardas, metricas as metricas_mod
from ...escolhas import Opcao, Pergunta, traduzir
from ...concierge.maquina import DECISOES_QUE_ENVIAM
from ...contexto import PERSONA_DONO
from ...estado import ENTRADA_SEM_TEXTO
from ...orcamento.regras import referencia_do_aceito
from ...escolhas import MAXIMO_DE_OPCOES
from ...saida import (
    BOTAO_PROCURAR,
    MAXIMO_DO_TEXTO,
    MAXIMO_DO_TEXTO_COM_BOTOES,
    OPCAO_O_QUE_VENDE,
    OPCAO_VER_O_MENU,
    detalhe_da_categoria,
    titulo_do_botao,
)
from ...saidas_do_ecra import o_que_se_junta, so_com_o_colega
from ...tls.erros import NOT_FOUND, UPSTREAM_DOWN, UPSTREAM_TIMEOUT
from ...tls.levantamento import ROTULO_DO_CONTACTO
from ...validador.render import BlocoInvalidoError, NomeComPrecoError, Oferta, renderizar
from ...validador.veredicto import Policy, medir_validacao, validar
from .ajuda import ajuda_do_turno, frase_das_categorias, lista_da_ajuda
from .apoio import (
    Dependencias,
    MOTIVO_CITACAO,
    _botao_do_turno,
    _opcao_do_turno,
    _resposta_estatica,
    chave_do_turno,
)
from .arestas import (
    FALHA_DE_MOMENTO,
    ORCAMENTO_EM_CURSO,
    ORCAMENTO_FECHADO,
    PERGUNTAS_DO_IDX,
    PESQUISA_EXPIRADA,
)
from .cancelamento import (
    com_o_aviso_do_cancelar,
    diz_qual_cancelar,
    pergunta_do_turno,
    resposta_ao_cancelar,
)
from .assuntos import COM_TEXTO, DESPEDIDA, agradeceu, decidido
from .cancelar_encomenda import larga_a_lista
from .encomendas import acerto_do_estagio
from .foto import foto_que_cabe, viu_a_foto
from .identificacao import resposta_ao_apagar
from .leitura import _texto_do_turno, e_saudacao, nao_quer_cancelar, oferece_um_colega, pediu_cancelamento
from .linhas import carrinho_vivo
from .menu import outra_vez_por_perceber, responder as responder_a_entrada
from .perguntas import PERGUNTAS, contar, pergunta_dos_ids
from .textos import (
    BOTAO_CANCELAR,
    BOTAO_HUMANO,
    FRASE_DO_AVISO,
    MSG_ABUSO,
    MSG_APRESENTACAO_SEM_NOME,
    MSG_CARTAO,
    MSG_COOLDOWN,
    MSG_DIGA_O_QUE_PROCURA,
    MSG_FORA_DE_AMBITO,
    MSG_IMAGEM_OU_COMPROVATIVO,
    MSG_IMAGEM_POR_PAGAR,
    MSG_IMAGEM_RECEBIDA,
    MSG_LIGUE_PARA_O_111,
    MSG_NAO_ENTENDI,
    MSG_PAUSADA,
    MSG_REPETIR,
    MSG_SAIDA_BLOQUEADA,
    MSG_SO_TEXTO,
    MSG_SO_TEXTO_POR_PAGAR,
    TEXTOS_DAS_ESCOLHAS,
    TEXTOS_DA_AJUDA,
    TEXTOS_DA_ENTRADA,
    TEXTOS_DA_JORNADA,
    TEXTOS_DOS_ASSUNTOS,
)


def _ofertas_de(estado: Mapping[str, Any]) -> tuple[Oferta, ...]:
    """As ofertas do estado como objectos `Oferta` do KAM-032."""
    convertidas = []
    for crua in estado.get("ofertas") or ():
        if isinstance(crua, Oferta):
            convertidas.append(crua)
        else:
            convertidas.append(
                Oferta(
                    sku=crua["sku"],
                    nome=crua["nome"],
                    preco_tipo=crua["preco_tipo"],
                    media_ref=crua.get("media_ref"),
                )
            )
    return tuple(convertidas)


def violacao_de_saida(
    texto: str,
    *,
    estado_da_tool: str | None = None,
    dominios_permitidos: Sequence[str] = (),
    skus: Sequence[str] = (),
    designacoes: Sequence[str] = (),
    referencias: Sequence[str] = (),
) -> str | None:
    """O que a guarda de saida recusa (§8.4), ou `None` se o texto pode sair.

    Devolve o nome da violacao e nao `bool`: o caminho e o mesmo, mas um painel
    que conte violacoes sem saber de que tipo manda olhar para o sitio errado.
    Os nomes sao os tres nao-`ok` do `guardas.VEREDICTOS_DE_SAIDA`.
    """
    veredicto = guardas.veredicto_de_saida(
        texto,
        estado_da_tool=estado_da_tool,
        dominios_permitidos=dominios_permitidos,
        skus=skus,
        designacoes=designacoes,
        referencias=referencias,
    )
    return None if veredicto == "ok" else veredicto


def _apresentacao(deps: Dependencias, estado: Mapping[str, Any] | None = None) -> str:
    """A frase que identifica o assistente automatico da loja (criterio 8, §8.4).

    **O nome e o `tenants.nome` do turno** (KAM-235), pela porta `loja`; sem ele,
    o `loja` da persona; sem nenhum, a frase sem nome, que identifica o
    assistente e nao a loja.

    **Um nome com digitos entra tal como e** («Kero 24»): decisao A do
    fundador, 2026-11-21, no bloco do KAM-235. So cai para a frase sem nome
    quando o nome esta vazio. A frase junta-se no `send` e no `handoff_prepare`
    (`com_apresentacao`), fora do *renderer* e do validador; a regra do §9.1 —
    o modelo nao escreve numeros — nao se aplica aqui, porque este nome nao vem
    do modelo: vem da base.
    """
    bruta = str(deps.persona.get("apresentacao") or "")
    lido = deps.loja(estado) if estado is not None else None
    nome = str(lido or deps.persona.get("loja") or "").strip()
    frase = bruta.replace("{loja}", nome) if nome else bruta.replace(" de {loja}", "")
    frase = frase.replace("{loja}", "").strip()
    return frase or MSG_APRESENTACAO_SEM_NOME


def _primeiro_turno(estado: Mapping[str, Any]) -> bool:
    """Se esta e a primeira mensagem **da conversa** (criterio 8).

    Conta as mensagens do assistente na janela: zero quer dizer que ainda nao
    respondemos nesta conversa. Nao se olha para o numero de mensagens do
    cliente — numa conversa que comeca com tres mensagens seguidas dele, as tres
    sao o primeiro turno nosso.
    """
    for mensagem in estado.get("messages") or ():
        papel = (
            mensagem.get("role")
            if isinstance(mensagem, Mapping)
            else getattr(mensagem, "type", None)
        )
        if papel in ("assistant", "ai"):
            return False
    return True


def validate(deps: Dependencias):
    """Linhas 29 a 31: a camada 1 e a camada 2 do §9.1, nesta ordem."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        blocos = list(rascunho.get("blocos") or ())
        facts = tuple(estado.get("facts") or ())
        repeticoes = int(estado.get("citation_retries") or 0)

        try:
            # **As ofertas constroem-se dentro do `try`** (KAM-033, criterio 4).
            # Uma designacao de catalogo com um valor dentro — «Camisa Azul, liga
            # para 9…» — faz a `Oferta` levantar `NomeComPrecoError`, e fora do
            # `try` isso **rebentava o turno**: o *job* voltava a fila e repetia
            # para sempre, uma PME hostil a desligar a sua propria conversa e a
            # gastar os *workers* das outras. Medido no ensaio da injeccao
            # indirecta. Vai pelo caminho do bloco invalido, que e o certo: a
            # resposta nao sai e, a segunda, um humano ve-a.
            ofertas = _ofertas_de(estado)
            saida = renderizar(blocos, facts, ofertas)
        except (BlocoInvalidoError, NomeComPrecoError):
            # **Um bloco invalido e defeito do `compose`, nao veredicto do
            # validador**, e nao ha codigo para ele: os sete veredictos do §9.1
            # sao todos sobre numeros do texto, e o `Verdict` recusa-se a
            # existir sem um deles. Conta-se nos mesmos dois contadores a mao —
            # o `medir_validacao` pedia um `Verdict` que nao se pode construir —
            # e segue pelo caminho da falha, que e o certo: a resposta nao sai.
            _contar_validacao(deps, estado, ok=False, repetiu=repeticoes + 1 <= 1)
            return {
                "draft": dict(
                    rascunho,
                    ok=False,
                    erros=("bloco_invalido",),
                    texto="",
                    botoes=(),
                    lista=(),
                    media_ref=None,
                ),
                "citation_retries": repeticoes + 1,
                "handoff_motivo": MOTIVO_CITACAO,
            }

        veredicto = validar(saida.texto, facts, Policy(), ofertas, vinculos=saida.vinculos)
        novas = repeticoes + (0 if veredicto.ok else 1)
        if deps.metricas is not None:
            medir_validacao(
                deps.metricas,
                estado["vertical"],
                veredicto,
                repetiu=not veredicto.ok and novas <= 1,
                handoff=not veredicto.ok and novas > 1,
                # **Sempre `True` neste grafo, e e uma propriedade e nao uma
                # coincidencia**: o `compose` so produz blocos, nunca prosa
                # livre. O `render_only_ratio` do §9.2 mede isso, e o dia em que
                # alguem puser um modelo a escrever a resposta, este argumento
                # passa a depender de onde ela veio.
                so_blocos=True,
            )
        return {
            "draft": dict(
                rascunho,
                ok=veredicto.ok,
                erros=veredicto.codigos,
                texto=saida.texto,
                botoes=saida.botoes,
                lista=saida.lista,
                # KAM-357: a imagem que o bloco `media` citou, posta pelo
                # *renderer*. Numa chave propria e nao no `media` da arte: esta e um
                # extra, e o `send` larga-a quando nao cabe (KAM-362).
                media_ref=saida.media,
            ),
            "citation_retries": novas,
            **({} if veredicto.ok else {"handoff_motivo": MOTIVO_CITACAO}),
        }

    return no


def _contar_validacao(
    deps: Dependencias, estado: Mapping[str, Any], *, ok: bool, repetiu: bool
) -> None:
    """Os contadores do §9.2 quando nao ha `Verdict` para o `medir_validacao`."""
    if deps.metricas is None:
        return
    vertical = estado["vertical"]
    deps.metricas.contar(metricas_mod.METRICA_VALIDATE, vertical)
    if not ok:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_FALHAS, vertical)
    if repetiu:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_REPETICOES, vertical)
    else:
        deps.metricas.contar(metricas_mod.METRICA_VALIDATE_HANDOFF, vertical)
    deps.metricas.contar(metricas_mod.METRICA_RENDER_ONLY, vertical)


def guard_out(deps: Dependencias):
    """Linhas 32 e 33: promessas, identidade e fuga de dados (§8.4, KAM-033).

    Le o `draft.texto`, que e o que o `send` envia — o texto **final**, depois do
    *renderer*, e nao os blocos. O estado da encomenda que a tool devolveu
    (`draft.dados.estado`) e o «evento» que deixa dizer «pago» (criterio 6).
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        dados = rascunho.get("dados") if isinstance(rascunho, Mapping) else None
        estado_da_tool = dados.get("estado") if isinstance(dados, Mapping) else None
        ofertas = [o for o in (estado.get("ofertas") or ()) if isinstance(o, Mapping)]
        # KAM-397: as linhas da loja sao *facts*. Uma morada nao e promessa, e o contacto que a
        # loja publica e o unico telefone que uma resposta leva.
        # As da ficha de um produto (KAM-388) levam `sku`, e nao tem essa excepcao.
        da_loja = [f.value for f in estado.get("facts") or () if f.kind == "store_line" and f.sku is None]
        violacao = violacao_de_saida(
            str(rascunho.get("texto") or ""),
            estado_da_tool=estado_da_tool if isinstance(estado_da_tool, str) else None,
            dominios_permitidos=deps.dominios_permitidos,
            skus=[
                *(str(o.get("sku") or "") for o in ofertas),
                # KAM-409: o numero de um pedido do contacto e um *fact*, e nao uma fuga.
                *(str(f.value) for f in estado.get("facts") or () if f.kind == "order_number"),
            ],
            designacoes=[*(str(o.get("nome") or "") for o in ofertas), *da_loja],
            referencias=[
                re.sub(r"\D", "", linha) for linha in da_loja if linha.startswith(f"{ROTULO_DO_CONTACTO}:")
            ],
        )
        if deps.metricas is not None:
            deps.metricas.contar(metricas_mod.METRICA_GUARD_OUT, violacao or "ok")
        if violacao is None:
            return {}
        return {"draft": dict(rascunho, violacao=violacao)}

    return no


def unknown_reply(deps: Dependencias):
    """Linha 19 -> 34: abaixo do limiar do IDX."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # Uma pergunta da normalizacao (KAM-062), se o `retrieve` a deixou: uma
        # so, pela ordem do `PERGUNTAS_DO_IDX`. Sem ela, o «nao encontrei».
        avisos = tuple(estado.get("avisos") or ())
        texto = MSG_NAO_ENTENDI
        if PESQUISA_EXPIRADA in avisos:
            # KAM-356: «ver mais» velho — a lista expirou, pede-se pesquisa nova.
            texto = FRASE_DO_AVISO[PESQUISA_EXPIRADA]
        elif (_opcao_do_turno(estado) is not None or _botao_do_turno(estado) == OPCAO_O_QUE_VENDE) and {UPSTREAM_DOWN, UPSTREAM_TIMEOUT} & set(avisos):
            # KAM-388: o artigo tocado existe, e foi a loja que nao respondeu.
            texto = FRASE_DO_AVISO[FALHA_DE_MOMENTO]
        else:
            for pergunta in PERGUNTAS_DO_IDX:
                if pergunta in avisos:
                    texto = FRASE_DO_AVISO[pergunta]
                    break
        ajuda = ajuda_do_turno(estado)
        if ajuda:
            # KAM-387. So sem outra pergunta por fazer: o `retrieve` nao a deixa com nenhuma.
            texto = f"{FRASE_DO_AVISO[NOT_FOUND]} {frase_das_categorias(())}"
            if ajuda.get("da_loja"):
                texto = TEXTOS_DA_AJUDA["o_que_vende" if ajuda["categorias"] else "sem_categorias"]
        texto = com_o_aviso_do_cancelar(estado, texto)
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes_seguros_da_guarda(estado, texto)
        if ajuda.get("categorias"):
            opcoes = lista_da_ajuda(ajuda)
            resposta["draft"]["botoes"], resposta["draft"]["lista"] = traduzir(
                PERGUNTAS["categorias"],
                tuple(Opcao(i, titulo_do_botao(i), detalhe_da_categoria(i)) for i in opcoes["ids"]),
                tuple(Opcao(i, titulo_do_botao(i)) for i in opcoes["saidas"]),
            )
        return resposta

    return no


def _resposta_a_imagem(estado: Mapping[str, Any]) -> tuple[str, tuple[str, ...]] | None:
    """KAM-384. O que se diz de uma imagem guardada que nenhum passo usa, e os toques que leva.

    `None` sem ela: uma imagem que nao ficou guardada tem os textos do KAM-481.
    """
    # Antes do `asset_id`: a que ainda se esta a guardar tem o botao e nao tem a referencia (KAM-402).
    if estado.get("anexo"):
        return MSG_IMAGEM_OU_COMPROVATIVO, (str(estado["anexo"]), BOTAO_PROCURAR, BOTAO_HUMANO)
    if not estado.get("asset_id"):
        return None
    por_pagar = estado.get("stage") == "awaiting_payment"
    return MSG_IMAGEM_POR_PAGAR if por_pagar else MSG_IMAGEM_RECEBIDA, (BOTAO_PROCURAR, BOTAO_HUMANO)


def ask_repeat(deps: Dependencias):
    """Linha 6 -> 34: a nota de voz que nao se percebeu (§10), ou o que nao traz texto."""
    from .entrega import com_a_pergunta_de_pe

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        botoes: tuple[str, ...] = ()
        acerto: dict[str, str] = {}
        if estado.get("input_kind") == ENTRADA_SEM_TEXTO and not estado.get("anexo"):
            acerto = await acerto_do_estagio(deps, estado)
            estado = {**estado, **acerto}
        if estado.get("input_kind") != ENTRADA_SEM_TEXTO:
            texto = MSG_REPETIR
        elif da_imagem := _resposta_a_imagem(estado):
            texto, botoes = da_imagem
        elif estado.get("stage") == "awaiting_payment":
            texto = MSG_SO_TEXTO_POR_PAGAR
        else:
            texto = MSG_SO_TEXTO
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes
        return {**resposta, **com_a_pergunta_de_pe(estado), **acerto}

    return no


def texto_seguro_da_guarda(estado: Mapping[str, Any], fora_de_ambito: str) -> str:
    """O texto do `safe_reply`, pelo que o levou la. Partilhado pelas verticais.

    `fora_de_ambito` e o texto proprio da vertical (o do Vendedor fala de
    produtos e pedidos, o da Rececionista de marcacoes). Os outros sao da
    plataforma e iguais nas duas.

    A ordem: uma **saida bloqueada** primeiro (a guarda de entrada deixou passar,
    e o que se recusa e a resposta), depois o veredicto de entrada.
    """
    rascunho = estado.get("draft")
    if isinstance(rascunho, Mapping) and rascunho.get("violacao"):
        return MSG_SAIDA_BLOQUEADA
    guarda = estado.get("guard")
    guarda = guarda if isinstance(guarda, Mapping) else {}
    veredicto = guarda.get("veredicto")
    if veredicto == "card_data":
        # O §8.4 manda **avisar o cliente** e nao guardar: a mensagem e outra, e
        # diz-lhe o que fazer.
        return MSG_CARTAO
    if veredicto == "abuse":
        return MSG_PAUSADA if guarda.get("escalada") == "pausa" else MSG_ABUSO
    if guarda.get("origem") == "cooldown":
        return MSG_COOLDOWN
    return fora_de_ambito


def botoes_seguros_da_guarda(estado: Mapping[str, Any], texto: str) -> tuple[str, ...]:
    """O botao de humano no *cool-down* e **sempre que o texto oferece um colega**.

    KAM-341 (defeito 1): «Prefere falar com um colega da loja?» saia sem o botao, e o
    «Sim» do turno seguinte ia ao modelo sem contexto. Uma pergunta sem saida.
    """
    guarda = estado.get("guard")
    if isinstance(guarda, Mapping) and guarda.get("origem") == "cooldown":
        return (BOTAO_HUMANO,)
    return (BOTAO_HUMANO,) if oferece_um_colega(texto) else ()


def safe_reply(deps: Dependencias):
    """Linhas 9, 17 e 33 -> 34: o texto seguro, escolhido pelo que o trouxe."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        fora = com_o_aviso_do_cancelar(estado, _fora_de_ambito_do_turno(estado))
        if (
            deps.jornada
            and estado.get("intent") == "outro"
            and e_saudacao(_texto_do_turno(estado))
        ):
            # KAM-358: «ola» recebia o fora de ambito com o botao de colega. So
            # na aresta 17 (o `intent` e do turno), e as guardas decidem primeiro.
            fora = TEXTOS_DA_JORNADA["boas_vindas"]
            if deps.ajuda_na_pesquisa:
                fora = f"{fora} {TEXTOS_DA_AJUDA['dica']}"
        if fora == MSG_FORA_DE_AMBITO and estado.get("intent") == "outro":
            fora = _do_assunto(deps, estado) or fora
        # KAM-384: uma legenda que nao pede nada («segue o comprovativo») fala da imagem.
        acerto: dict[str, str] = {}
        da_imagem = None
        if fora == MSG_FORA_DE_AMBITO and (estado.get("asset_id") or estado.get("anexo")):
            acerto = await acerto_do_estagio(deps, estado)
            da_imagem = _resposta_a_imagem({**estado, **acerto})
        if da_imagem is not None:
            fora = da_imagem[0]
        escolha = estado.get("escolha_do_turno") or {}
        a_repetir = escolha.get("repetir") if estado.get("intent") == "outro" else None
        frase = escolha.get("frase") or "qual_das_opcoes"
        pede_a_opcao = TEXTOS_DAS_ESCOLHAS[frase]
        if a_repetir:
            fora = pede_a_opcao
            if escolha.get("por_perceber"):
                fora = pede_a_opcao = outra_vez_por_perceber(deps, estado, com_opcoes=True) or fora
                if fora == TEXTOS_DA_ENTRADA["continuo_sem_perceber"]:
                    a_repetir = com_o_colega(a_repetir)
        elif fora == MSG_FORA_DE_AMBITO and da_imagem is None:
            fora = outra_vez_por_perceber(deps, estado) or fora
        entrada = await responder_a_entrada(deps, estado, primeiro_turno=_primeiro_turno(estado))
        if entrada is not None:
            fora = entrada.texto
        dos_dados = resposta_ao_apagar(deps, estado)
        if dos_dados is not None:
            fora = dos_dados[0]
        texto = texto_seguro_da_guarda(estado, fora)
        resposta = _resposta_estatica(texto)
        resposta["draft"]["botoes"] = botoes_seguros_da_guarda(estado, texto)
        if da_imagem is not None and texto == da_imagem[0]:
            resposta["draft"]["botoes"] = da_imagem[1]
        if a_repetir and texto == pede_a_opcao:
            # KAM-458: as mesmas opcoes, com os mesmos ids. O toque volta a confirmar-se no no
            # que o recebe.
            resposta["draft"]["botoes"], resposta["draft"]["lista"] = traduzir(
                Pergunta("repetida", efeito=True), tuple(Opcao(**o) for o in a_repetir)
            )
        a_cancelar = pergunta_do_turno(estado)
        if a_cancelar is not None and texto == a_cancelar["texto"]:
            # KAM-399. A guarda que decidiu outra coisa ficou com o texto dela, e sem estes botoes.
            resposta["draft"]["botoes"] = a_cancelar["botoes"]
            resposta["draft"]["lista"] = a_cancelar["lista"]
        if entrada is not None and texto == entrada.texto:
            resposta["draft"]["botoes"], resposta["draft"]["lista"] = entrada.botoes, entrada.lista
        if dos_dados is not None and texto == dos_dados[0]:
            resposta["draft"]["botoes"] = dos_dados[1]
        return {**resposta, **acerto}

    return no


def com_o_colega(opcoes: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """KAM-672. As opcoes que o cliente ja tinha, com o colega no fim se la nao estava e ainda cabe."""
    tem = any(o["id"] in (BOTAO_HUMANO, "menu:humano") for o in opcoes) or len(opcoes) >= MAXIMO_DE_OPCOES
    colega = {"id": BOTAO_HUMANO, "rotulo": titulo_do_botao(BOTAO_HUMANO), "detalhe": ""}
    return (*(dict(o) for o in opcoes), *(() if tem else (colega,)))


def _do_assunto(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """KAM-583: a resposta a uma despedida, ou ao que so a loja faz num pedido ja registado."""
    dito = decidido(estado)
    if dito not in COM_TEXTO:
        return None
    if dito != DESPEDIDA:
        return TEXTOS_DOS_ASSUNTOS[dito]
    if estado.get("asset_id") or estado.get("anexo"):
        return None  # a legenda «obrigado»: responde-se a imagem
    if deps.varias_linhas and estado.get("stage") == "awaiting_confirm" and carrinho_vivo(deps, estado) is not None:
        return TEXTOS_DOS_ASSUNTOS["por_registar"]
    return TEXTOS_DOS_ASSUNTOS["de_nada" if agradeceu(_texto_do_turno(estado)) else "esta_bem"]


def _fora_de_ambito_do_turno(estado: Mapping[str, Any]) -> str:
    """O texto de fora de ambito, ou o do «aceito» que nao se aceita (KAM-220).

    Entra **no lugar** do fora de ambito, e nao antes das guardas: uma saida
    bloqueada, um cartao ou um abuso continuam a decidir primeiro.
    """
    avisos = tuple(estado.get("avisos") or ())
    for aviso in (ORCAMENTO_FECHADO, ORCAMENTO_EM_CURSO):
        if aviso in avisos:
            return FRASE_DO_AVISO[aviso]
    # KAM-341: o cancelar (defeito 5) e o botao que nao conhecemos (defeito 2),
    # **so quando foi o `classify` que mandou para aqui** (aresta 17). A aresta 9
    # tambem chega com o fora de ambito, e la «nao quero saber de futebol» nao e
    # cancelamento nenhum, nem o carrinho foi largado (achado 1 da revisao). O
    # `intent` e do turno (`reiniciar`), pelo que a aresta 9 o ve a `None`.
    if estado.get("intent") == "outro":
        botao = _botao_do_turno(estado)
        if (
            botao == BOTAO_CANCELAR
            or pediu_cancelamento(_texto_do_turno(estado))
            or nao_quer_cancelar(_texto_do_turno(estado))
            or diz_qual_cancelar(estado)
            or larga_a_lista(estado)
        ):
            return resposta_ao_cancelar(estado)
        # Um «Aceito» cuja proposta nao se leu e nosso e nao e desconhecido:
        # «Obrigado» seria falso (achado 2 da revisao). Fica o fora de ambito,
        # com o botao de colega.
        if botao and referencia_do_aceito(botao) is None:
            return MSG_DIGA_O_QUE_PROCURA
    return MSG_FORA_DE_AMBITO


def com_apresentacao(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> str:
    """A identificacao do §8.4 na **primeira** mensagem da conversa.

    **Vive aqui e nao no `compose`, e a diferenca e o criterio 8 inteiro.** A
    primeira versao punha-a num bloco do `compose`, e a revisao adversarial
    mediu o que isso deixava de fora (achado 5): as arestas da linha 34
    (`unknown_reply`, `ask_repeat`, `safe_reply` -> `send`) e o ramo `degraded`
    da linha 37 **passam ao lado do `compose`**, e o `send` escreve a resposta
    na janela de qualquer maneira — pelo que no turno seguinte o
    `_primeiro_turno` ja era falso e a apresentacao nunca mais acontecia. Tres
    sondas, tres conversas, **zero** identificacoes.

    O `send` e o `handoff_prepare` sao os dois unicos sitios por onde uma
    mensagem sai (linha 35, e o §11 para a mensagem de espera), pelo que esta
    funcao cobre os sete caminhos de saida de uma vez.
    """
    if not _primeiro_turno(estado):
        return texto
    frase = _apresentacao(deps, estado)
    return frase + "\n" + texto if frase else texto


def com_o_111(estado: Mapping[str, Any], texto: str) -> str:
    """KAM-607: com uma duvida, a resposta da loja leva a frente para onde ligar.

    A frente, e nao no fim: uma pergunta tem de acabar em «?» para o «sim» do turno seguinte valer. Um texto que com ela
    nao caiba com botoes nao se corta: o `saida.accao_que_cabe` passa-os a uma lista.
    """
    if not (estado.get("guard") or {}).get("duvida_de_perigo"):
        return texto
    return f"{MSG_LIGUE_PARA_O_111}\n\n{texto}"[:MAXIMO_DO_TEXTO]


def com_saida(
    deps: Dependencias, estado: Mapping[str, Any], rascunho: Mapping[str, Any], texto: str
) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """`(botoes, lista)` do rascunho, com as saidas que lhe faltam (KAM-599, `saidas_do_ecra.py`).

    Um texto que nao cabe com botoes nao e caso a parte: o `saida.accao_que_cabe` passa-os a linhas de uma lista.
    """
    botoes, lista = tuple(rascunho.get("botoes") or ()), tuple(rascunho.get("lista") or ())
    guarda = estado.get("guard")
    travada = isinstance(guarda, Mapping) and (guarda.get("veredicto") == "abuse" or guarda.get("origem") == "cooldown")
    if (
        not (deps.jornada and deps.estado_da_conversa and deps.menu_de_entrada)  # sem o menu, «Ver o menu» e um beco
        or travada  # a conversa parou de proposito
        # O botao e da Meta, e nao se junta a outros. Com um texto comprido nao vai, e as saidas ja podem ir.
        or (rascunho.get("pede_localizacao") and len(texto) <= MAXIMO_DO_TEXTO_COM_BOTOES)
        or rascunho.get("media")
    ):
        return botoes, lista
    ids = [o if isinstance(o, str) else str(o["id"]) for o in lista or botoes]
    vivo = carrinho_vivo(deps, estado)
    juntar = o_que_se_junta(
        ids,
        em_lista=bool(lista),
        cart_id=str(vivo["cart_id"]) if vivo is not None else None,
        por_pagar=estado.get("stage") == "awaiting_payment",
    )
    if estado.get("persona") == PERSONA_DONO:
        # KAM-632: o menu e o do cliente, e o dono nao tem nenhum. O botao repetia-lhe a mesma frase.
        juntar = tuple(i for i in juntar if i != OPCAO_VER_O_MENU)
    novas = tuple({"id": i, "titulo": titulo_do_botao(i)} for i in juntar)
    if so_com_o_colega(ids):
        return juntar, ()
    if lista:
        return botoes, (*lista, *novas)
    return (*botoes, *(novas if any(isinstance(b, Mapping) for b in botoes) else juntar)), ()


def send(deps: Dependencias):
    """Linha 35: o Outbound, com `idempotency_key = turn_id:seq`.

    **E tambem a porta do concierge (KAM-114, linha 40).** Com a politica ligada
    e sem decisao humana no estado, este no **nao envia**: devolve o pedido de
    aprovacao e o `r_send` desvia para o `draft_prepare`. Depois da decisao o
    grafo volta aqui, agora com `concierge.decisao` no estado, e envia.

    O desvio e aqui e nao a entrada de cada caminho porque sao **cinco** as
    arestas que chegam a este no, e uma resposta estatica e uma mensagem ao
    cliente tanto como uma composta — ver a nota da linha 35 em `arestas.py`.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        rascunho = estado.get("draft") or {}
        texto = str(rascunho.get("texto") or "")
        if not texto:
            # Um envio vazio nao e um envio. Acontece se um no anterior falhar a
            # escrever o rascunho, e e melhor nao enviar nada do que enviar uma
            # mensagem em branco a um cliente.
            return {}

        concierge = dict(estado.get("concierge") or {})
        decisao = concierge.get("decisao")
        if decisao is None:
            # **A politica le-se aqui, uma vez por turno.** Sem *cache*: e o que
            # faz desactiva-la ter efeito no turno seguinte (criterio 8). Se a
            # leitura falhar, a excepcao **sobe** e o turno falha sem enviar —
            # ver a nota do `concierge/politica.py`.
            if deps.concierge.activa(estado["tenant_id"]):
                return {"concierge": dict(concierge, estado="a_aprovar")}
        elif decisao not in DECISOES_QUE_ENVIAM:
            # Defesa em profundidade: o `r_draft` ja nao encaminha para ca uma
            # decisao que nao envia. Se um dia encaminhar, **nao sai mensagem**.
            return {}

        # A imagem do rascunho (KAM-246): a chave do STO da arte do social. So
        # vai quando existe, pelo que as portas e os duplos sem `media` nao mudam.
        # A lista seleccionavel (KAM-375), pela mesma razao: so vai quando existe.
        final = com_o_111(estado, com_apresentacao(deps, estado, texto))
        botoes, lista = com_saida(deps, estado, rascunho, final)
        # KAM-395: a base recusa o botao com um texto de mais de 1024 caracteres, e a pergunta sai so.
        pede = bool(rascunho.get("pede_localizacao")) and len(final) <= MAXIMO_DO_TEXTO_COM_BOTOES
        # A fotografia do produto (KAM-362) larga-se quando nao cabe; a arte nao.
        media = rascunho.get("media") or (
            None if pede else foto_que_cabe(deps, estado, rascunho.get("media_ref"), final, botoes=botoes, lista=lista)
        )
        await deps.saida.enfileirar(
            estado,
            final,
            chave=_chave_de_envio(estado, concierge),
            botoes=botoes,
            **({"media": str(media)} if media else {}),
            **({"lista": lista} if lista else {}),
            **({"pede_localizacao": True} if pede else {}),
        )
        # Conta-se o que o no perguntou, sem as saidas que se juntaram aqui.
        ids = [b if isinstance(b, str) else b["id"] for b in (*(rascunho.get("botoes") or ()), *(rascunho.get("lista") or ()))]
        contar(deps, estado, pergunta_dos_ids(ids), "apresentada")
        # A resposta entra na janela: e o que faz o `_primeiro_turno` do turno
        # seguinte saber que ja falamos, e o que o §12 manda guardar.
        return {
            "messages": [{"role": "assistant", "content": texto}],
            "concierge": dict(concierge, estado="enviado"),
            **viu_a_foto(deps, estado, media),
        }

    return no


def _chave_de_envio(
    estado: Mapping[str, Any], concierge: Mapping[str, Any]
) -> str:
    """A chave de idempotencia do envio.

    `{draft_id}:send` quando o envio veio de uma decisao (criterio 2), e
    `turn_id:seq` no caminho normal (KAM-031, criterio 4).

    **Sao duas chaves e nao uma, e a razao e a do KAM-029.** No concierge, o
    envio e consequencia da **decisao** e nao do turno: dois cliques de aprovacao
    concorrentes sao o mesmo `draft_id` e tem de dar **um** envio, e e o que a
    chave do rascunho garante. A chave do turno tambem o daria aqui — o turno e
    o mesmo —, mas deixava de o dar no dia em que uma decisao pudesse chegar
    depois de o turno ter avancado, e e a chave que o criterio nomeia.
    """
    draft_id = concierge.get("draft_id")
    if draft_id:
        return f"{draft_id}:send"
    return chave_do_turno(estado)
