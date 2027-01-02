"""O no `classify`: decide por regras primeiro, e o modelo so se elas nao decidirem.

O §15.1 escreve-o pelo nome — «Router so se as regras nao decidem» — e o §8.4
repete-o para os guardrails. Um botao `confirm:*` **nunca** passa por modelo: e
dinheiro, e a intencao esta no identificador do botao, nao no texto.

As regras vivem em `leitura.py`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from kamba_core.idx import usos

from ...degradacao import MOTIVO_BREAKER, MOTIVO_DESTINO
from ...escolhas import Aberta, Opcao, frase_limpa
from ...guardas.entrada import sem_o_turno
from ...guardas.regras import MARCA_PERIGO
from ...llm.erros import ErroDeLlm
from ...orcamento.regras import referencia_do_aceito
from ...saida import (
    OPCAO_O_QUE_VENDE,
    OPCAO_VER_O_MENU,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_MAIS,
    PREFIXO_DE_REFAZER,
    PREFIXO_DE_SEGUIR,
    PREFIXO_DO_NAO_RECEBI,
    PREFIXO_DO_MEIO,
)
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from ...tls.correccao import respondeu_a_correccao
from ...tls.saida_da_encomenda import diz_que_nao_recebeu, escreveu_um_dia, respondeu_se_recebeu
from ...tls.preparacao import escreveu_uma_saida
from ...validador.render import PREFIXO_DE_QUANTIDADE, PREFIXO_DE_RESULTADO, sku_cabe_no_id
from ...tls.entrega import ENTREGA
from . import leitura_da_sugestao as da_sugestao
from . import sugestoes
from .ajuda import escreveu_uma_referencia, quantas_do_codigo
from .apoio import (
    Dependencias,
    MOTIVO_PEDIDO,
    MOTIVO_RECLAMACAO,
    MOTIVO_PERIGO,
    ORIGEM_SEM_DESTINO,
    _avisos_com,
    _botao_do_turno,
    _fora_do_ciclo,
    _mensagens_deste_turno,
    com_codigos,
    numero_do_pedido,
    registar_entrada,
)
from .arestas import INTENCOES
from .assuntos import CONTACTO, DESCONTO, DESPEDIDA, DIA_DA_ENTREGA, DO_MODELO, MUDAR_A_ENTREGA, PAGAR, TAXA, assunto_do_turno, decidido, fala_de_um_meio, pede_os_dados
from .cancelamento import avisos_do_cancelar, diz_qual_cancelar, ler_o_que_continua, nada_a_cancelar
from .cancelar_encomenda import larga_a_lista, resposta_confirmada
from .classificador import PERIGO
from .escolha import (
    _pergunta_da_quantidade,
    _ultima_oferta_valida,
    oferta_largada,
    opcoes_que_o_texto_escolhe,
    quantidade_do_artigo_mostrado,
    respondeu_a_quantidade,
    so_responde_ao_que_largou,
)
from .ficha import quer_outro_produto
from .frases_do_carrinho import pedido_escrito
from .entrega import escolha_de as escolha_da_entrega
from .entrega import ja_respondeu, toque_na_entrega
from .guardado import botao_do_lembrete, retomar_no_classify
from .identificacao import fechar_a_pergunta, fora_do_assunto, no_classify as dados_no_classify, perguntar_outra_vez
from .incerta import largar_o_carrinho
from .leitura import (
    DEIXAM_O_COMPROVATIVO,
    _COMPRA_DA_OFERTA,
    _separar_o_cancelamento,
    _texto_do_turno,
    aceitou_o_colega,
    compra_pela_quantidade,
    e_saudacao,
    intencao_por_regras,
    pede_o_comprovativo,
    nomeia_artigo,
    nao_quer_cancelar,
    pede_desconto,
    pediu_cancelamento,
    pergunta_o_que_vende,
    recusou_o_colega,
    quer_cancelar,
    regra_incerta,
    sem_acento_minusculo,
    so_pelo_preco,
    so_sim_ou_nao,
)
from .leitura_da_entrega import fala_de_quando
from .linhas import carrinho_vivo, toque_do_carrinho, toque_no_ponto
from .menu import SO_DO_MENU, o_que_a_resposta_escolhe, pergunta_pelo_assistente, so_saudou
from .orcamento import _decidir_o_aceito, _ultimo_sob_consulta, pediu_para_aceitar, pediu_uma_conta
from .meios import encomenda_do_toque, escreveu_um_meio, toque_no_meio
from .pagamento import _pedido_por_escolher, fala_de_pagar
from .pedido_visto import pedido_em_conversa
from .perguntas import contar, opcoes_abertas, pergunta_do_id, pergunta_dos_ids
from .ponto_da_compra import COM_CARRINHO, ponto_da_compra, registou_um_pedido
from .encomendas import POR_PAGAR, ainda_se_paga, ler_abertas, por_confirmar
from .pos_venda import da_o_numero_do_pedido
from .refazer import pedido_a_refazer
from .passos import (
    CLARA,
    JUNTAR,
    LARGAR,
    MODELO,
    PASSAR,
    REGISTAR,
    VAGA,
    larga_sem_o_dizer,
    o_que_quer,
    permitido,
    quer_esvaziar,
    respondeu_a_esvaziar,
    serve_outra_vez,
    situacao,
    um_colega,
)
from .variantes import id_da_resposta, respondeu_ao_eixo
from .textos import BOTAO_CANCELAR, BOTAO_HUMANO
from .voltar import passo_anterior, pediu_para_voltar


async def _chamar_o_classificador(
    classificador: Any, texto: str, estado: Mapping[str, Any], ponto: str | None = None
) -> Any:
    """O `deps.classificador`, pelo estado quando ele o aceita (KAM-359), e com o ponto da conversa (KAM-587).

    O `ClassificadorDeIntencao` precisa do *tenant* (`com_estado`); um classificador
    so de texto — os duplos dos ensaios — chama-se como antes.
    """
    com_estado = getattr(classificador, "com_estado", None)
    if com_estado is not None:
        return await _fora_do_ciclo(com_estado, texto, estado, *(() if ponto is None else (ponto,)))
    return await _fora_do_ciclo(classificador, texto)


async def _com_o_disjuntor(
    deps: Dependencias, estado: Mapping[str, Any], chamar: Any, *args: Any
) -> tuple[Any, str | None]:
    """`(resposta, motivo da falha)` de uma chamada ao modelo, contada no disjuntor do *tenant*.

    **A degradacao a meio do turno, e e o criterio 1 do KAM-037.** O turno **nao** falha e
    **nao** volta a fila: quem chama segue pelo caminho deterministico e responde no mesmo turno.

    Apanha-se o `ErroDeLlm` e **mais nada**: um erro do checkpointer ou da base sobe, porque
    nao e degradacao (§14, linha do checkpointer indisponivel). Ver o `degradacao.py`.
    """
    tenant_id = estado["tenant_id"]
    decidido = False
    try:
        resposta = await chamar(*args)
    except ErroDeLlm as erro:
        decidido = True
        return None, deps.degradacao.registar_falha(tenant_id, erro)
    else:
        decidido = True
        deps.degradacao.registar_sucesso(tenant_id)
        return resposta, None
    finally:
        # **A tentativa de meio-aberto larga-se se ninguem a julgou**, e e a correccao do achado
        # C7. O `pode_chamar_o_llm` marcou-a como entregue; se o classificador levantar algo que
        # **nao** e um `ErroDeLlm` — um erro da base, um defeito nosso —, a excepcao sobe (e bem:
        # nao e degradacao) mas o disjuntor ficava com a tentativa pendurada pelo prazo da pausa.
        # Nesse intervalo o `aberto()` e falso, pelo que os turnos nasciam normais e degradavam
        # aqui com `motivo="breaker"` — um erro que nao e do modelo a produzir turnos degradados
        # contados como avaria dele.
        #
        # O `absolver` e exactamente isto: «a resposta chegou e **nao** diz nada sobre a saude do
        # backend». Nao toca na contagem.
        if not decidido:
            deps.degradacao.absolver(tenant_id)


def classify(deps: Dependencias):
    """Linhas 11 a 17: a intencao. Regras primeiro, modelo so se preciso (§15.1)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        aberta, recusas = None, ()
        botao = _botao_do_turno(estado)
        if not botao and so_responde_ao_que_largou(deps, estado, _texto_do_turno(estado)):
            estado = dict(estado, ultima_oferta=None)  # KAM-597: so neste turno. «quero essa» ainda a acha
        if deps.entrega and ja_respondeu(estado):
            # KAM-395. O `guard_in` ja leu a resposta: e o `cart_build` que mostra o passo seguinte.
            return fechar_a_pergunta(estado, {"intent": "comprar"})
        # KAM-394. Um dado do cliente, ou o pedido de os apagar, nunca chega ao modelo.
        dos_dados = await dados_no_classify(deps, estado)
        if dos_dados is not None:
            contar(deps, estado, pergunta_do_id(botao) if botao else None, "toque")
            return dos_dados
        # KAM-399. «sim» a «Quer cancelar o pedido …?» vale pelo toque. So as regras o leem.
        escrito = None if botao else await resposta_confirmada(deps, estado)
        if escrito is not None:
            contar(deps, estado, pergunta_do_id(escrito), "escrito")
            return fechar_a_pergunta(
                estado, {"intent": "encomenda", "botao": escrito, "input_kind": "interactive"}
            )
        if deps.tradutor and botao:
            contar(deps, estado, sugestoes.pergunta_do_toque(estado, botao), "toque")
            actual = _artigo_a_vista_de_uma_quantidade_antiga(deps, estado, botao)
            if actual is not None:
                # KAM-458: a lista e de antes da flag e nao diz de que artigo e. Mostra-se o que
                # esta a vista, com a lista de agora.
                estado = dict(estado, botao=actual)
        elif deps.tradutor:
            aberta = await opcoes_abertas(deps, estado)
            recusas = da_sugestao.ler_a_recusa(deps, estado, aberta)[1]
            if recusas:
                # KAM-413: «não quero» fala da sugestao, e o que vem ao lado segue o caminho de sempre.
                estado = dict(estado, escolha_do_turno={"recusas": recusas})
        # KAM-393. O carrinho de outra conversa volta antes de a frase ir a qualquer regra.
        delta = await retomar_no_classify(deps, estado) or await _intencao(estado, aberta)
        if decidido(delta) == PAGAR:
            delta = await _para_onde_se_paga(estado, delta)
        if botao and estado.get("botao") != botao and estado.get("botao"):
            delta = dict(delta, botao=estado["botao"])
        if aberta is not None and "botao" not in delta and not delta.get("escolha_do_turno"):
            pergunta = pergunta_dos_ids([o.id for o in aberta.opcoes])
            respondida = delta.get("intent") == "comprar" and pergunta in ("quantidades", "resultados", "artigo", "variante", "sugestao")
            contar(deps, estado, pergunta, "escrito" if respondida else "sem_correspondencia")
        if estado.get("pedido_por_escolher") and "pedido_por_escolher" not in delta and delta.get(
            "intent"
        ) != "encomenda":
            # A pergunta «qual pedido?» vale **um** turno (achado 2 da revisao da
            # emenda ao KAM-318): o turno que nao vai ao `order_status` larga-a
            # aqui, ou um token de oito letras meia hora depois («campanha») ainda
            # ia ao pagamento. O que vai ao `order_status` larga-a la.
            delta = dict(delta, pedido_por_escolher=None)
        if (
            _separar_o_cancelamento(estado)[0]
            and estado.get("input_kind") != "interactive"
            and not str(delta.get("botao") or "").startswith(PREFIXO_DE_SEGUIR)
            and not (deps.varias_linhas and pedido_escrito(deps, estado) is not None)
            and _larga_num_lote(estado, delta)
        ):
            # KAM-426: «cancela» e, no mesmo lote, outro pedido. O carrinho larga-se na
            # mesma: o botao dele continua no ecra.
            delta = {
                **largar_o_carrinho(deps, estado), **await ler_o_que_continua(deps, estado), **delta
            }
            delta["avisos"] = avisos_do_cancelar(estado, delta)
            if delta.get("intent") != "comprar":
                delta = {**oferta_largada(estado), **delta}
        if _pergunta_da_quantidade(deps, estado) is not None and (
            delta.get("cart", ...) is None or delta.get("intent") not in ("comprar", "outro", "info_loja")
        ):
            # KAM-426: o cliente largou o artigo ou mudou de assunto, e um «2» daqui a dez
            # minutos ja nao e a resposta. Com a jornada o artigo continua a ser «esse».
            ultima = dict(delta.get("ultima_oferta") or estado["ultima_oferta"])
            ultima.pop("quantidade_por_dizer", None)
            delta = dict(delta, ultima_oferta=ultima if deps.jornada else None)
        if estado.get("variante") and (delta.get("cart", ...) is None or quer_outro_produto(estado)):
            delta = dict(delta, variante=None)  # KAM-389: largou a compra
        if recusas:
            delta["escolha_do_turno"] = {**(delta.get("escolha_do_turno") or {}), "recusas": recusas}
        if (
            deps.estado_da_conversa
            and delta.get("intent") == "confirmar"
            and not botao
            and not permitido(REGISTAR, CLARA, ponto_da_compra(deps, estado))
        ):
            # KAM-587. O fim da linha: por muito que um caminho novo se engane, so um toque regista.
            delta = _perguntar_o_que_quer(estado, aberta)
        return fechar_a_pergunta(estado, delta)

    def _larga_num_lote(estado: dict[str, Any], delta: Mapping[str, Any]) -> bool:
        """Se o «não quero» de um lote larga mesmo o carrinho (KAM-587).

        «não quero esta cor» e «quero 2 da verde» trocam o unico artigo que la esta. Com mais artigos, ou sem
        uma compra a seguir, ninguem disse para largar os outros: ficam, e o resumo mostra-os.
        """
        if not deps.estado_da_conversa or _fonte_de_largar(estado) == CLARA:
            return True
        vivo = carrinho_vivo(deps, estado)
        return vivo is None or (len(vivo["linhas"]) == 1 and delta.get("intent") == "comprar")

    def _fonte_de_largar(estado: dict[str, Any]) -> str:
        """A regra que leu o cancelamento. Num lote basta uma mensagem que o diga com as letras todas."""
        ditas = [t for t in _mensagens_deste_turno(estado) or [_texto_do_turno(estado)] if pediu_cancelamento(t)]
        return VAGA if all(larga_sem_o_dizer(t) for t in ditas) else CLARA

    def _perguntar_o_que_quer(estado: dict[str, Any], aberta: Aberta | None) -> dict[str, Any]:
        """KAM-587. Nao se percebeu: as opcoes que ele ja tinha, ou por onde comecar. Nada muda."""
        if (dos_dados := perguntar_outra_vez(deps, estado)) is not None:
            return dos_dados
        tinha = serve_outra_vez(aberta, carrinho_vivo(deps, estado) is not None)
        delta = _repetir(
            estado, o_que_quer(deps, estado, aberta), "ambigua", "qual_das_opcoes" if tinha else "o_que_quer"
        )
        delta["escolha_do_turno"]["por_perceber"] = True  # KAM-672: uma escolha por desempatar nao conta
        return delta

    def _do_modelo(
        estado: dict[str, Any], lida: str | None, aberta: Aberta | None, texto: str
    ) -> dict[str, Any]:
        """KAM-587. O que a leitura do modelo pode fazer. O que nao pode, pergunta-se."""
        ponto = ponto_da_compra(deps, estado)
        if lida is None:
            return _perguntar_o_que_quer(estado, aberta)
        if lida == PERIGO:
            return _do_perigo(estado)
        if lida == "humano" and not permitido(PASSAR, MODELO, ponto):
            return _repetir(estado, um_colega(deps, estado), "ambigua", "um_colega")
        if lida == "comprar" and not permitido(JUNTAR, MODELO, ponto):
            # O artigo mostra-se, e e o cliente que o junta.
            return {"intent": "produto"} if nomeia_artigo(texto) else _perguntar_o_que_quer(estado, aberta)
        return fora_do_assunto(deps, estado) if lida == "outro" else {"intent": lida}

    async def _escolhida(
        estado: dict[str, Any], opcao: Opcao, como: str
    ) -> dict[str, Any]:
        """A resposta escrita vale pelo toque na opcao: o resto do grafo le o id (KAM-458)."""
        contar(deps, estado, sugestoes.pergunta_do_toque(estado, opcao.id), como)
        tocado = {"botao": opcao.id, "input_kind": "interactive"}
        return {**await _intencao(dict(estado, **tocado), None), **tocado}

    def _repetir(
        estado: dict[str, Any], opcoes: tuple[Opcao, ...], como: str, frase: str = "qual_das_opcoes"
    ) -> dict[str, Any]:
        """As opcoes outra vez, sem adivinhar. As de artigo passam pelo `retrieve`, que as le de novo.

        As de uma sugestao (KAM-413) levam a saida delas, o «Não, obrigado».
        """
        contar(deps, estado, pergunta_dos_ids([o.id for o in opcoes]), como)
        seguir = next((o.id for o in opcoes if o.id.startswith(PREFIXO_DE_SEGUIR)), None)
        artigos = tuple(o for o in opcoes if pergunta_do_id(o.id) == "resultados")
        return {
            "intent": "produto" if artigos else "outro",
            "escolha_do_turno": {
                "repetir": tuple(
                    {"id": o.id, "rotulo": o.rotulo, "detalhe": o.detalhe} for o in artigos or opcoes
                ),
                "frase": frase,
                **({"seguir": seguir} if seguir else {}),
            },
        }

    def _pelo_assunto(estado: dict[str, Any], texto: str, aberta: Aberta | None) -> dict[str, Any] | None:
        """KAM-583: o que se diz de um pedido ja feito nao e uma procura no catalogo. Vale nos dois modos."""
        dito = assunto_do_turno(estado)
        if dito in (None, DESPEDIDA) or (deps.comprovativo and pede_o_comprovativo(texto)):
            return None
        return _servir(estado, dito, aberta)

    def _da_despedida(estado: dict[str, Any], aberta: Aberta | None) -> dict[str, Any] | None:
        """«obrigado», «ok», «até amanhã»: nao vai ao modelo."""
        return _servir(estado, DESPEDIDA, aberta) if assunto_do_turno(estado) == DESPEDIDA else None

    def _servir(estado: dict[str, Any], dito: str, aberta: Aberta | None) -> dict[str, Any]:
        """O caminho de um assunto. **Nenhum muda o carrinho nem o pedido**: mostra-se, ou oferece-se o colega."""
        com_as_opcoes = dito in (DESPEDIDA, PAGAR, MUDAR_A_ENTREGA, DIA_DA_ENTREGA)
        if dito == PAGAR and deps.consulta_da_encomenda and fala_de_um_meio(estado):
            com_as_opcoes = False  # KAM-681: «aceitam multicaixa?» leva a lista dos meios, e um botao para o carrinho
        if com_as_opcoes and (por_fechar := _por_fechar(estado, aberta)) is not None:
            if dito == DIA_DA_ENTREGA:
                por_fechar["escolha_do_turno"] = {**por_fechar["escolha_do_turno"], "frase": "dia_com_a_loja"}
            if dito == PAGAR and pede_os_dados(estado):
                por_fechar["escolha_do_turno"] = {**por_fechar["escolha_do_turno"], "frase": "paga_se_depois"}
            return por_fechar
        com_carrinho = estado.get("stage") == "awaiting_confirm" and carrinho_vivo(deps, estado) is not None
        if dito == PAGAR and com_carrinho and not (deps.consulta_da_encomenda and pede_os_dados(estado)):
            dito = DESPEDIDA  # sem opcoes a mostrar: o texto diz que falta registar o pedido, e como se continua
        intencao = {TAXA: "info_loja", CONTACTO: "info_loja", PAGAR: "encomenda"}.get(dito, "outro")
        return {"intent": intencao, "escolha_do_turno": {"assunto": dito}}

    async def _para_onde_se_paga(estado: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
        """KAM-681. «como pago?», «manda o IBAN»: qual e o pedido, para o `payment_resume` responder logo.

        `pagar` leva o numero do unico por pagar, ou do que esta em conversa: os dados saem da cobranca dele, e
        nunca sem pedido. Vazio, nao ha pedido nenhum, e diz-se como se paga. Em tudo o resto segue para o
        `order_status`, como antes: varios, um por aceitar ou com um pagamento por resolver, a leitura que falhou,
        o numero que o cliente escreveu, outro pedido em conversa, e a frase que so o modelo leu como de pagar.
        """
        if not deps.consulta_da_encomenda or not pede_os_dados(estado):
            return delta
        if estado.get("stage") == "awaiting_confirm" and carrinho_vivo(deps, estado) is not None:
            numero = ""  # fala do carrinho, e nao de outro pedido que tenha por pagar
        else:
            abertas = await ler_abertas(deps, estado)
            if abertas is None or numero_do_pedido(_texto_do_turno(estado)) is not None:
                return delta
            if fala_de_um_meio(estado):
                if any(e.estado == POR_PAGAR for e in abertas):
                    return delta  # quer mudar de meio, e o pedido tem esse botao
                numero = ""  # os que ha ja estao pagos: pergunta pela loja
            elif abertas:
                pagaveis = [e.numero_publico for e in abertas if ainda_se_paga(e)]
                em_conversa = pedido_em_conversa(deps, estado)
                deste = [n for n in pagaveis if n == em_conversa] if em_conversa else pagaveis
                if len(deste) != 1 or deps.encomenda_a_pagar is None or assunto_do_turno(estado) != PAGAR:
                    return delta
                numero = deste[0]
            else:
                numero = ""
        return dict(delta, intent="encomenda", escolha_do_turno={"assunto": PAGAR, "pagar": numero})

    def _por_fechar(estado: dict[str, Any], aberta: Aberta | None) -> dict[str, Any] | None:
        """As opcoes do carrinho que ainda nao e um pedido, outra vez, ou `None` se nao ha nenhum a frente."""
        if aberta is None or estado.get("stage") != "awaiting_confirm" or carrinho_vivo(deps, estado) is None:
            return None
        ids = [o.id for o in aberta.opcoes]
        regista = any(i.startswith((PREFIXO_DE_CONFIRMACAO, PREFIXO_DO_MEIO)) for i in ids)
        return _repetir(estado, aberta.opcoes, "ambigua", "toque_para_pedir" if regista else "toque_para_escolher")

    def _so_sim_ou_nao(estado: dict[str, Any], texto: str, aberta: Aberta | None) -> Opcao | dict[str, Any] | None:
        """KAM-587. Um «não» sozinho com um carrinho aberto, que nenhuma opcao leu: nao diz nada a um modelo.

        Repetem-se as opcoes que estavam a vista. Sem elas (a leitura falhou, ou a pergunta ainda nao saiu),
        mostra-se o carrinho. Nenhum dos dois o muda.
        """
        vivo = carrinho_vivo(deps, estado)
        if vivo is None or not so_sim_ou_nao(texto):
            return None
        if aberta is not None:
            return _repetir(estado, aberta.opcoes, "ambigua")
        return Opcao(f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}", "")

    async def _pelo_modelo(
        estado: dict[str, Any], texto: str, aberta: Aberta
    ) -> dict[str, Any] | None:
        """O desempate do modelo, entre as opcoes oferecidas (KAM-458).

        `None` e «nenhum»: segue o caminho de sempre, porque o cliente pode ter mudado de
        assunto. Se o modelo falha, mostram-se as opcoes outra vez.
        """
        escolhida, motivo = await _com_o_disjuntor(
            deps,
            estado,
            _fora_do_ciclo,
            deps.classificador_de_escolha.escolher,
            texto,
            aberta.para_o_modelo,
            estado,
        )
        if motivo is not None and motivo != MOTIVO_DESTINO:
            return _repetir(estado, aberta.opcoes, "prazo")
        opcao = next((o for o in aberta.para_o_modelo if o.id == escolhida), None)
        if opcao is not None and deps.estado_da_conversa and opcao.id == BOTAO_HUMANO:
            return _do_modelo(estado, "humano", aberta, texto)
        return None if opcao is None else await _escolhida(estado, opcao, "modelo")

    def _ponto(estado: dict[str, Any], aberta: Aberta | None) -> str:
        return situacao(deps, estado, None if aberta is None else pergunta_dos_ids([o.id for o in aberta.opcoes]))

    async def _a_segunda_leitura(
        estado: dict[str, Any], texto: str, aberta: Aberta | None, intencao: str | None
    ) -> dict[str, Any] | None:
        """KAM-587. «quero», «tem» e «quanto» sao uma procura, a nao ser que se esteja a falar de um pedido.

        So com um carrinho ou um pedido em conversa, ou com uma regra que casou a meio da frase
        (`regra_incerta`), e que se pergunta ao modelo, e so uma leitura que fale do pedido ou da loja muda a
        da regra. `None` e «fica a regra», tambem com o modelo em baixo.
        """
        incerta = regra_incerta(texto, intencao)
        if intencao not in ("produto", "preco_stock") and not incerta:
            return None
        em_conversa = (
            ponto_da_compra(deps, estado) in COM_CARRINHO
            or registou_um_pedido(estado)
            or pedido_em_conversa(deps, estado) is not None
        )
        if not incerta and not em_conversa:
            return None
        if deps.classificador is None or _sem_destino(estado) or not deps.degradacao.pode_chamar_o_llm(estado["tenant_id"]):
            return None
        lida, _ = await _com_o_disjuntor(
            deps, estado, _chamar_o_classificador, deps.classificador, texto, estado, _ponto(estado, aberta)
        )
        if lida in DO_MODELO and DO_MODELO[lida] != DESPEDIDA:
            return _servir(estado, DO_MODELO[lida], aberta)
        return _do_modelo(estado, lida, aberta, texto) if lida in ("encomenda", "pagamento_estado", "info_loja", "humano", PERIGO) else None

    async def _intencao(estado: dict[str, Any], aberta: Aberta | None) -> dict[str, Any]:
        botao = _botao_do_turno(estado)
        if deps.menu_de_entrada and not estado.get("degradado") and so_saudou(estado):
            # KAM-383. Duas saudacoes seguidas correm num turno so, e nenhuma vai ao modelo.
            return {"intent": "outro"}
        if pediu_para_voltar(estado) and (volta := passo_anterior(deps, estado, aberta)) is not None:
            return await _escolhida(estado, Opcao(volta, ""), "escrito")
        if botao.startswith(PREFIXO_DE_CONFIRMACAO):
            # **Um botao de confirmacao nunca passa por modelo.** E dinheiro, e
            # a intencao esta no identificador do botao e nao no texto: um
            # classificador neste caminho era um modelo a decidir se uma
            # encomenda se cria.
            return {"intent": "confirmar"}
        if toque_no_meio(deps, estado) is not None:
            # KAM-400. Escolher como se paga cria a encomenda, como o `confirm:`; depois de ela
            # existir, e mudar de meio.
            return {
                "intent": "confirmar" if encomenda_do_toque(deps, estado) is None else "encomenda"
            }
        if botao == BOTAO_HUMANO:
            return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
        # KAM-037. **Um `menu:*` decide em TODOS os turnos, degradado ou nao**, e
        # a primeira versao so o lia no caminho degradado — o achado C1 da
        # revisao adversarial, e critico. O `degradado` e um campo do turno e o
        # botao **fica no ecra do WhatsApp**: o turno seguinte, com o modelo
        # recuperado, deixava de reconhecer os identificadores que nos proprios
        # emitimos — o `menu:humano` nao abria *handoff* e o identificador cru ia
        # ao modelo como texto do cliente, contra a regra do §15.1 que o
        # cabecalho deste modulo escreve para o `confirm:*`.
        if botao in SO_DO_MENU:
            # KAM-383. O `safe_reply` responde. Quem vai comprar ou procurar larga o artigo de que se
            # falava, e com o modelo em baixo ouve logo que o catalogo nao se consulta.
            if botao == OPCAO_VER_O_MENU:
                return {"intent": "outro"}
            if botao == OPCAO_O_QUE_VENDE and deps.ajuda_na_pesquisa:
                return {"intent": "produto"}  # KAM-670: o `retrieve` le as categorias
            return {"intent": "produto" if estado.get("degradado") else "outro", "ultima_oferta": None}
        opcao = _intencao_da_opcao(botao)
        if opcao is not None:
            if opcao == "humano" and botao.startswith(PREFIXO_DO_NAO_RECEBI):
                return {"intent": opcao, "handoff_motivo": MOTIVO_RECLAMACAO}
            return _com_motivo_de_humano({"intent": opcao})
        if not botao and aberta is not None:
            # KAM-675. Antes do «cancelar» e da conversa com o modelo: «não» e a resposta ao «Recebeu?».
            respondida = respondeu_se_recebeu([o.id for o in aberta.opcoes], frase_limpa(_texto_do_turno(estado)))
            if respondida is not None:
                return await _escolhida(estado, Opcao(respondida, ""), "escrito")
        if not botao and deps.consulta_da_encomenda and diz_que_nao_recebeu(frase_limpa(_texto_do_turno(estado))):
            # KAM-675. Sem a pergunta a vista, so se ha uma entregue por confirmar: o `order_status` mostra-a.
            if await por_confirmar(deps, estado):
                return {"intent": "encomenda"}
        if deps.menu_de_entrada and not botao:
            # KAM-383. Antes do «cancelar»: «não quero», a frente de um carrinho guardado, larga-o.
            # KAM-563: vale com o modelo em baixo, que serve o toque nos mesmos botoes.
            escolhidas = o_que_a_resposta_escolhe(_texto_do_turno(estado), aberta)
            if len(escolhidas) == 1:
                return await _escolhida(estado, escolhidas[0], "escrito")
            if escolhidas:
                return _repetir(estado, escolhidas, "ambigua")
        if deps.tradutor and not botao:
            # KAM-413. Antes do «cancelar» e do carrinho escrito: «quero os três» fala da sugestao.
            escolhidas = da_sugestao.o_que_a_resposta_escolhe(deps, estado, aberta)
            if len(escolhidas) == 1:
                return await _escolhida(estado, escolhidas[0], "escrito")
            if escolhidas:
                return _repetir(estado, escolhidas, "ambigua")
        if quer_outro_produto(estado):
            # KAM-388. O `safe_reply` pede o que procura; o «quero 2» seguinte ja nao e deste.
            return {"intent": "outro", "ultima_oferta": None}
        if deps.pontos and toque_no_ponto(botao) is not None:
            # KAM-397. Escolher onde se levanta e a etapa da compra, como as opcoes do carrinho.
            return {"intent": "comprar"}
        if deps.entrega and toque_na_entrega(botao) is not None:
            return {"intent": "comprar"}  # KAM-395, pela mesma razao
        if deps.carrinhos_guardados is not None and botao_do_lembrete(botao) is not None:
            return {"intent": "comprar"}  # KAM-393: o `cart_build` traz o carrinho, ou larga-o
        if deps.varias_linhas and toque_do_carrinho(botao) is not None:
            # KAM-392. Alterar, remover ou continuar e a etapa da compra: a mesma intencao, e
            # o `cart_build` le a accao no id. Nunca passa por modelo, pela razao do `confirm:`.
            return {"intent": "comprar"}
        if deps.varias_linhas and not botao and pedido_escrito(deps, estado) is not None:
            if any(quer_cancelar(t) for t in _mensagens_deste_turno(estado)):
                # KAM-460: «cancela a encomenda da camisa azul» pode ser a que ja esta registada.
                # O artigo sai do carrinho na mesma, e diz-se que a encomenda continua.
                lido = await ler_o_que_continua(deps, estado, larga=False)
                return {"intent": "comprar", **lido, "avisos": avisos_do_cancelar(estado, lido)}
            # KAM-392. «tira a camisa», «ver carrinho»: antes do cancelamento, porque «não
            # quero o perfume» com tres artigos no carrinho nao os larga a todos.
            return {"intent": "comprar"}
        if not botao:
            # KAM-398. Escrito vale pelo toque: traz o carrinho, e nao cria encomenda.
            numero = await pedido_a_refazer(deps, estado, aberta)
            if numero is not None:
                return {
                    "intent": "comprar",
                    "botao": f"{PREFIXO_DE_REFAZER}{numero}",
                    "input_kind": "interactive",
                }
        texto_do_turno = _texto_do_turno(estado)
        ao_eixo = None if botao else respondeu_ao_eixo(deps, estado, texto_do_turno)
        if ao_eixo is not None and (ao_eixo.escolhas or ao_eixo.por_dizer):
            # KAM-389. Antes do cancelar: «não quero azul» responde ao «Que cor quer?», e nao larga tudo.
            # Um valor so vale pelo toque; com a quantidade, ou com dois eixos, le-o o `cart_build`.
            identificador = id_da_resposta(estado, ao_eixo)
            if identificador is not None:
                return await _escolhida(estado, Opcao(identificador, ""), "escrito")
            return {"intent": "comprar"}
        if (
            not botao
            and aberta is not None
            and respondeu_a_correccao([o.id for o in aberta.opcoes], frase_limpa(texto_do_turno))
        ):
            # KAM-411. Antes do cancelar: «não quero» a mudanca que a loja propos deixa o pedido e o
            # carrinho como estao. So o toque escolhe.
            return _repetir(estado, aberta.opcoes, "ambigua", "toque_para_escolher")
        if not botao and larga_a_lista(estado):
            # KAM-399. «deixa estar» a «Qual quer cancelar?»: nao cancela, e nao volta a perguntar.
            return {"intent": "outro", "cancelamento_pedido": nada_a_cancelar(estado)}
        if deps.estado_da_conversa and not botao:
            da_pergunta = respondeu_a_esvaziar(aberta, texto_do_turno)
            if da_pergunta is not None:
                return await _escolhida(estado, Opcao(da_pergunta, ""), "escrito")
            if (
                pediu_cancelamento(texto_do_turno)
                and carrinho_vivo(deps, estado) is not None
                and not permitido(LARGAR, _fonte_de_largar(estado), ponto_da_compra(deps, estado))
            ):
                # KAM-587. «não quero esta cor» nao diz que se larga tudo.
                return _repetir(estado, quer_esvaziar(deps, estado), "ambigua", "quer_esvaziar")
        if botao == BOTAO_CANCELAR or pediu_cancelamento(texto_do_turno):
            # O §7.3 nao tem no de cancelamento, e nao precisa: o cancelar e um
            # `outro` que larga o carrinho, e o `safe_reply` (aresta 17) responde
            # com o `MSG_CANCELADO` — ver o `_fora_de_ambito_do_turno`. O carrinho
            # larga-se aqui porque um `confirm:` que chegasse depois encontrava
            # `awaiting_confirm` e criava a encomenda que o cliente cancelou.
            #
            # KAM-341 (defeito 5): ate aqui saia com o texto de fora de ambito
            # («So posso ajudar com os produtos…»), e era esse o limite do atalho
            # que este comentario levava, sem credor vivo. Com a frase propria,
            # o comportamento fica completo e o atalho pago.
            #
            # KAM-460: a encomenda que ja esta no COM nao se cancela aqui (e do KAM-399).
            # Le-se, e o `safe_reply` diz que ela continua.
            return {
                "intent": "outro",
                **oferta_largada(estado),
                **largar_o_carrinho(deps, estado),
                **await ler_o_que_continua(deps, estado),
            }

        if not botao and nao_quer_cancelar(texto_do_turno):
            # KAM-460. «não quero cancelar» nao larga nada, e apaga o que o colega ia ler.
            return {"intent": "outro", "cancelamento_pedido": nada_a_cancelar(estado)}

        if not botao and diz_qual_cancelar(estado):
            # KAM-460. A referencia a seguir ao «cancelar» diz qual, e nao pede o estado dele.
            return {"intent": "outro", **await ler_o_que_continua(deps, estado, larga=False)}

        # KAM-220. O botao «Aceito» decide como os outros identificadores
        # nossos, antes do texto e do modo degradado. Desde o KAM-226 leva a
        # referencia da proposta, e decide por ela.
        referencia_do_botao = referencia_do_aceito(botao)
        if referencia_do_botao is not None:
            aceito = await _decidir_o_aceito(deps, estado, referencia_do_botao)
            if aceito is not None:
                return aceito

        if deps.jornada and deps.paginacao and botao.startswith(PREFIXO_DE_MAIS):
            # KAM-356. «Ver mais» e um **botao**, nao uma 10.a intencao: reusa a
            # intencao `produto` (aresta 11 -> `retrieve`), que le o cursor do
            # `id` e a continuacao do estado. Um cursor velho vira «a pesquisa
            # expirou» no `retrieve`, e as nove intencoes ficam lista fechada.
            return {"intent": "produto"}

        texto = texto_do_turno
        if aberta is not None and escreveu_um_meio(deps, estado, aberta, texto):
            # KAM-480: percebeu-se. So no carrinho e que o toque regista um pedido.
            do_carrinho = any(o.id.startswith(PREFIXO_DO_MEIO) for o in aberta.opcoes)
            frase = "toque_para_pedir" if do_carrinho else "toque_para_escolher"
            return _repetir(estado, aberta.opcoes, "ambigua", frase)
        if aberta is not None and any(
            escreveu([o.id for o in aberta.opcoes], frase_limpa(texto))
            for escreveu in (escreveu_uma_saida, escreveu_um_dia)
        ):
            return _repetir(estado, aberta.opcoes, "ambigua", "toque_para_escolher")
        ja_escolheu = (
            carrinho_vivo(deps, estado) is not None
            or registou_um_pedido(estado)
            or pedido_em_conversa(deps, estado) is not None
        )
        if deps.ajuda_na_pesquisa and not botao and pergunta_o_que_vende(texto, ja_escolheu=ja_escolheu):
            # KAM-670. Nao nomeia nada, e a pesquisa dizia-lhe «Não encontrei». Vale pelo toque, sem modelo.
            return await _escolhida(estado, Opcao(OPCAO_O_QUE_VENDE, ""), "escrito")
        if deps.menu_de_entrada and not botao and recusou_o_colega(estado, texto):
            vivo = carrinho_vivo(deps, estado)
            volta = OPCAO_VER_O_MENU if vivo is None else f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}"
            return await _escolhida(estado, Opcao(volta, ""), "escrito")
        if pergunta_pelo_assistente(deps, estado) is not None:
            return fora_do_assunto(deps, estado)  # KAM-672: responde-lhe o `menu.responder`, e o nome por dizer fica por dizer
        achadas = opcoes_que_o_texto_escolhe(deps, estado, texto, aberta)
        if achadas:
            # KAM-458. Antes da pesquisa e do modo degradado: as regras nao precisam de modelo.
            if len(achadas) == 1:
                return await _escolhida(estado, achadas[0], "escrito")
            return _repetir(estado, da_sugestao.com_a_saida(achadas, aberta), "ambigua")
        if ao_eixo is not None and aberta is not None and pergunta_dos_ids([o.id for o in aberta.opcoes]) == "variante":
            return {"intent": "comprar"}  # KAM-389: «sim» ao «Que cor quer?», e o `cart_build` volta a perguntar
        if estado.get("degradado"):
            # KAM-037. **O turno ja nasceu degradado** (disjuntor aberto,
            # contrapressao): nao se vai ao modelo nem para tentar. A intencao
            # sai dos identificadores de botao/lista e das palavras-chave, que e
            # o criterio 4 — e o botao decide antes do texto, pela razao escrita
            # no `intencao_sem_llm`.
            # KAM-426: a resposta a uma pergunta nossa nao precisa de modelo. O modo nao
            # serve compras, e sai a explicacao dele (`MSG_SEM_CATALOGO`), e nao o menu.
            if not botao:
                # KAM-563: as mesmas regras do modo normal, e pela mesma ordem, nas que levam a uma
                # intencao de `SERVIDAS`. O «aceito» de um orcamento fechado ou em curso e `outro`: da o menu.
                das_regras = intencao_por_regras(texto)
                if aceitou_o_colega(estado, texto):
                    return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
                do_assunto = _pelo_assunto(estado, texto, aberta)
                if do_assunto is not None:
                    return do_assunto
                if _quer_o_comprovativo(deps, texto, das_regras) or _e_de_um_pedido(
                    deps, estado, texto, das_regras
                ):
                    return {"intent": "encomenda"}
                if respondeu_a_quantidade(deps, estado, texto):
                    return {"intent": "comprar"}
                if das_regras is None and pediu_para_aceitar(texto):
                    aceito = await _decidir_o_aceito(deps, estado)
                    if aceito is not None and aceito["intent"] == "humano":
                        return aceito
                if das_regras is None and (despedida := _da_despedida(estado, aberta)) is not None:
                    return despedida
            return _com_motivo_de_humano({"intent": _intencao_degradada(botao, texto)})

        # A condicao e escrita assim, e nao como a do `guard_in`, para a mutacao
        # do gate 8 que ancora naquela continuar a ter um so sitio.
        e_um_toque = estado.get("input_kind") == "interactive"
        if e_um_toque:
            # KAM-341 (defeito 2): **um botao que nao conhecemos nao reclassifica
            # texto** — nem o antigo da janela, nem o identificador como frase.
            # Sai pelo `safe_reply`, que pede o que o cliente procura.
            registar_entrada(deps, estado, "opcao_expirada")
            return {"intent": "outro"}
        if aceitou_o_colega(estado, texto):
            # KAM-341 (defeito 1): o «sim» a «Prefere falar com um colega da loja?».
            return {"intent": "humano", "handoff_motivo": MOTIVO_PEDIDO}
        do_assunto = _pelo_assunto(estado, texto, aberta)
        if do_assunto is not None:
            return do_assunto
        intencao = intencao_por_regras(texto)
        if _quer_o_comprovativo(deps, texto, intencao):
            return {"intent": "encomenda"}
        if intencao is None and deps.jornada and e_saudacao(texto):
            # KAM-358: a saudacao nao vai ao modelo. Sai pelo `safe_reply`
            # (aresta 17), que responde com as boas-vindas em vez do fora de ambito.
            return {"intent": "outro"}
        if await escreveu_uma_referencia(deps, estado, texto, intencao):
            # KAM-387: a referencia de um artigo da loja e uma pesquisa, e nao vai ao modelo.
            return {"intent": "produto"}
        lido = com_codigos(deps, texto)
        if _e_de_um_pedido(deps, estado, texto, intencao):
            return {"intent": "encomenda"}
        if intencao in (None, "produto", "preco_stock", "comprar") and (
            respondeu_a_quantidade(deps, estado, texto)
            or compra_pela_quantidade(lido, com_carrinho=carrinho_vivo(deps, estado) is not None)
            or (deps.codigo_do_artigo and (quantas_do_codigo(texto) or 1) > 1)
            or quantidade_do_artigo_mostrado(deps, estado, texto) is not None
        ):
            return {"intent": "comprar"}
        if (
            deps.jornada
            and intencao in (None, "produto", "comprar")
            and _COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto))
            and not nomeia_artigo(lido)
            and _ultima_oferta_valida(deps, estado) is not None
        ):
            # KAM-358 (achado 3): «quero esse», «sim, quero» ou «2» depois de um
            # artigo mostrado sao a compra desse artigo, e vao ao `cart_build`.
            return {"intent": "comprar"}
        if (
            deps.ajuda_na_pesquisa
            and aberta is not None
            and intencao in (None, "produto", "comprar")
            and _COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto))
            and not nomeia_artigo(lido)
            and any(pergunta_do_id(o.id) == "resultados" for o in aberta.opcoes)
        ):
            # KAM-387: «quero esse» a frente de varios. Nenhum e «esse»: mostram-se outra vez.
            return _repetir(estado, aberta.opcoes, "ambigua")
        if deps.entrega and intencao not in ("humano", "comprar", "encomenda", "pagamento_estado") and fala_de_quando(
            texto, escolha_da_entrega(estado).get("modo") == ENTREGA
        ):
            return _servir(estado, DIA_DA_ENTREGA, aberta)  # KAM-642
        if deps.ajuda_na_pesquisa and intencao in (None, "produto", "preco_stock") and so_pelo_preco(texto):
            # KAM-641. «o mais barato» e «alguma coisa até 2000» nao nomeiam nada: o `retrieve` le os precos.
            return {"intent": "preco_stock"}
        # KAM-220. **Depois das regras, e so onde elas nao decidiram outra
        # coisa** (achado 2 da revisao): «quero falar com um humano, o total esta
        # errado» e um pedido de humano, e «qual e o total da minha encomenda?»
        # uma consulta. O «aceito» decide-se pela base, nunca pelo modelo: e o
        # ultimo pedido do cliente que diz se ha proposta para aceitar.
        if intencao in (None, "outro") and pediu_para_aceitar(texto):
            aceito = await _decidir_o_aceito(deps, estado)
            if aceito is not None:
                return aceito
        # Criterio 2: **uma conta, um desconto ou um total nunca se fazem**. A
        # frase vai ao `retrieve` como pergunta de preco; sem produto nomeado,
        # o do ultimo orcamento do cliente volta a oferecer-se ao dono.
        if intencao in (None, "produto", "preco_stock") and (pediu_uma_conta(texto) or pede_desconto(texto)):
            anterior = await _ultimo_sob_consulta(deps, estado)
            if anterior is not None:
                return {"intent": "preco_stock", "orcamento": dict(anterior, negociacao=True)}
            if pede_desconto(texto):
                return _servir(estado, DESCONTO, aberta)  # KAM-641: ia a pesquisa do catalogo
            if intencao is None:
                return {"intent": "preco_stock"}
        if intencao is None and (despedida := _da_despedida(estado, aberta)) is not None:
            return despedida
        if deps.estado_da_conversa and intencao is None and (
            sem_mais := _so_sim_ou_nao(estado, texto, aberta)
        ) is not None:
            return await _escolhida(estado, sem_mais, "escrito") if isinstance(sem_mais, Opcao) else sem_mais
        if deps.estado_da_conversa and intencao is not None:
            segunda = await _a_segunda_leitura(estado, texto, aberta, intencao)
            if segunda is not None:
                return segunda
        if (
            intencao is None
            and aberta is not None
            and aberta.para_o_modelo
            and deps.classificador_de_escolha is not None
            and not _sem_destino(estado)
            and deps.degradacao.pode_chamar_o_llm(estado["tenant_id"])
        ):
            desempatada = await _pelo_modelo(estado, texto, aberta)
            if desempatada is not None:
                return desempatada
        if intencao is None and deps.classificador is not None and not _sem_destino(estado):
            tenant_id = estado["tenant_id"]
            if not deps.degradacao.pode_chamar_o_llm(tenant_id):
                # O disjuntor fechou a porta entre o `ingest` e aqui — ou
                # abriu-a outro turno **deste tenant**. **Nao se chama**, e
                # degrada-se: a pergunta e `pode_chamar_o_llm` e nao «esta
                # aberto» porque e ela que consome a tentativa de meio-aberto.
                return _degradar(deps, estado, MOTIVO_BREAKER, botao, texto)
            escolhida, motivo = await _com_o_disjuntor(
                deps,
                estado,
                _chamar_o_classificador,
                deps.classificador,
                texto,
                estado,
                *((_ponto(estado, aberta),) if deps.estado_da_conversa else ()),
            )
            if motivo is not None and motivo != MOTIVO_DESTINO:
                return _degradar(deps, estado, motivo, botao, texto)
            # KAM-364: sem destino, a intencao e a das regras, como sem a flag.
            # Um valor fora das nove **nao** entra no estado: o `r_intent`
            # mandava-o a `other` de qualquer maneira, e escrever no estado uma
            # intencao que o dicionario nao tem punha-a a viajar no checkpoint.
            if escolhida == PERIGO:
                return _do_perigo(estado)
            if escolhida in DO_MODELO:
                # KAM-583: a mesma lista das regras, para o que elas nao conhecem dito de outra maneira.
                return _servir(estado, DO_MODELO[escolhida], aberta)
            intencao = escolhida if escolhida in INTENCOES else None
            if deps.estado_da_conversa and motivo is None and not (
                intencao in (None, "outro") and deps.pesquisa_por_descricao and usos.e_um_pedido(texto)
            ):
                return _do_modelo(estado, intencao, aberta, texto)
        if intencao in (None, "outro") and deps.pesquisa_por_descricao and usos.e_um_pedido(texto):
            # KAM-415: nem as regras nem um modelo decidiram, e a lista diz que artigo ele descreve. O «outro»
            # do modelo tambem e nao decidir. O «humano» manda: ele le melhor uma queixa que fala de um artigo.
            return {"intent": "produto"}
        if intencao in (None, "outro"):
            return fora_do_assunto(deps, estado)
        return _com_motivo_de_humano({"intent": intencao})

    return no


def _quer_o_comprovativo(deps: Dependencias, texto: str, intencao: str | None) -> bool:
    """KAM-407: a consulta do pedido traz o botao do comprovativo.

    Um colega, uma compra ou uma pergunta sobre a loja na mesma mensagem vem primeiro.
    """
    return deps.comprovativo and intencao in DEIXAM_O_COMPROVATIVO and pede_o_comprovativo(texto)


def _e_de_um_pedido(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, intencao: str | None
) -> bool:
    """Se a mensagem da um pedido a consultar. Vale nos dois modos (KAM-563): nao precisa de modelo."""
    if (
        (intencao in (None, "outro", "encomenda", "pagamento_estado")
         or (intencao == "produto" and fala_de_pagar(texto)))
        and not pediu_para_aceitar(texto)
        and _pedido_por_escolher(deps, estado, texto)
    ):
        # Emenda ao KAM-318: a referencia depois de um «qual pedido?» e a
        # resposta a ele, e vai ao `order_status` (aresta 14), que a declara.
        # «quero pagar o X» cai em `produto` pelas regras, e so com «pag…»
        # se le como pagamento (achado 3); um «aceito» e do orcamento
        # (achado 6).
        return True
    # KAM-426: o numero do pedido e a consulta dele, e nao vai ao modelo.
    return intencao in (None, "pagamento_estado", "produto") and da_o_numero_do_pedido(
        estado, texto, intencao
    )


def _artigo_a_vista_de_uma_quantidade_antiga(
    deps: Dependencias, estado: Mapping[str, Any], botao: str
) -> str | None:
    """O `opt:` do ultimo artigo, quando o toque e um `qty:{n}` sem `sku` (KAM-458)."""
    if not botao.startswith(PREFIXO_DE_QUANTIDADE) or botao.count(":") != 1:
        return None
    ultima = _ultima_oferta_valida(deps, estado)
    if ultima is None or not sku_cabe_no_id(ultima["sku"]):
        return None
    return f"{PREFIXO_DE_RESULTADO}{ultima['sku']}"


def _sem_destino(estado: Mapping[str, Any]) -> bool:
    """A guarda deste turno ja viu o modelo negado por destino (KAM-364)."""
    guarda = estado.get("guard")
    return isinstance(guarda, Mapping) and guarda.get("origem") == ORIGEM_SEM_DESTINO


def _intencao_da_opcao(botao: str) -> str | None:
    """A intencao que um id de opcao nosso abre — `menu:*`, ou `opt:`/`var:`/`qty:`
    do *select-first* (KAM-375) —, ou `None`.

    O *import* e no corpo pela razao do `_intencao_degradada`.
    """
    from .degradado.intencoes import intencao_da_opcao

    return intencao_da_opcao(botao)


def _intencao_degradada(botao: str, texto: str) -> str:
    """A intencao sem LLM. **O `import` e no corpo e nao no topo.**

    E o idioma da casa — o `_valores_derivados` do `metricas.py`, o
    `pediu_cancelamento` do `leitura.py` — e aqui e necessidade e nao estilo: o
    `degradado/intencoes.py` importa os ficheiros das etapas, e o `import` no corpo
    mantem essa a unica direccao ao carregar o pacote. Ver a nota do `degradado/intencoes.py`.
    """
    from .degradado.intencoes import intencao_sem_llm

    return intencao_sem_llm(botao, texto)


def _do_perigo(estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-607. A excepcao ao «um modelo nao passa a conversa» do KAM-587: aqui nao se pergunta, passa-se.

    A frase sai da janela, como na guarda: a passagem nao poe resposta la, e o turno seguinte voltava a le-la.
    """
    return {"intent": "humano", "handoff_motivo": MOTIVO_PERIGO, "messages": sem_o_turno(estado, MARCA_PERIGO)}


def _com_motivo_de_humano(delta: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta o `handoff_motivo` quando a intencao e `humano`.

    **Existe porque havia tres saidas do `classify` a repetir a mesma regra**, e
    a quarta — a do modo degradado — ia ser a primeira a esquece-la: um cliente
    que toque `menu:humano` com o LLM em baixo ia a *handoff* **sem motivo**, e o
    `_resumo` que o colega recebe nomeia o motivo. Uma regra em quatro sitios e
    uma regra que vai divergir.
    """
    if delta.get("intent") == "humano":
        return dict(delta, handoff_motivo=MOTIVO_PEDIDO)
    return delta


def _degradar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    motivo: str,
    botao: str,
    texto: str,
) -> dict[str, Any]:
    """O delta de um turno que degradou **a meio**: o motivo e a intencao.

    Promove a entrada deste turno na janela do detector de normal a degradada — o
    `ingest` ja o contou como normal, e o `turn_id` e o que impede os dois
    registos de valerem como dois turnos (ver o `registar_turno`).
    """
    deps.degradacao.registar_turno(estado["tenant_id"], estado["turn_id"], motivo)
    return _com_motivo_de_humano(
        {"degradado": {"motivo": motivo}, "intent": _intencao_degradada(botao, texto)}
    )
