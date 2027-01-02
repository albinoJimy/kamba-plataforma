"""Etapa **confirmacao**: `confirm_gate` e `create_order`.

A confirmacao e o botao, nunca o texto: e dinheiro.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from ...encomenda_incerta import CRIADA
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO, Confirmation
from ...tls.erros import (
    LIMIT_EXCEEDED,
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    Fact,
)
from ...tls.entrega import LEVANTAMENTO, MORADA_EM_FALTA, TAXA_MUDADA
from ...tls.levantamento import PONTO_SEM_STOCK, factos_das_linhas
from ...tls.meios import MOTIVOS_DO_MEIO
from .antes_do_resumo import com_o_que_falta_saber
from .apoio import (
    Dependencias,
    MOTIVO_UPSTREAM,
    _aviso_do_erro,
    _avisos_com,
    _botao_do_turno,
    _com_retry,
    _invocar,
    chave_do_turno,
)
from .arestas import (
    ENCOMENDA_POR_CONFIRMAR,
    MEIO_INDISPONIVEL,
    MEIO_POR_ESCOLHER,
    MORADA_POR_REPETIR,
    PONTO_POR_LER,
    PEDIDO_JA_REGISTADO,
    STALE_CONFIRMATION,
)
from .carrinho import _o_carrinho_outra_vez
from .identificacao import antes_da_encomenda, tratar
from .entrega import entrega_em_falta, escolha_de
from .incerta import MARCAS_DA_DUVIDA, deixar_anotada, perguntar_ao_com
from .meios import meios_do_carrinho, toque_no_meio
from .pedido_visto import viu
from .textos import MEIO_POR_EXTENSO


def confirm_gate(deps: Dependencias):
    """Linhas 23 e 24: as tres perguntas do criterio 4, e as tres por `and`.

    **Nao se devolve qual delas falhou** — a mensagem ao cliente e a mesma, e
    dizer qual era um oraculo, pela razao que o `Confirmation.autoriza` do
    KAM-028 ja tinha escrito.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        dos_dados = await tratar(deps, estado)
        if dos_dados is not None:
            return dos_dados
        carrinho = estado.get("cart")
        botao = _botao_do_turno(estado)
        no_estagio = estado.get("stage") == "awaiting_confirm"
        # KAM-397: um carrinho sem ponto nao se confirma, e o botao dele nunca saiu. O que chega
        # aqui e o de um carrinho anterior: cai no ramo que o mostra outra vez, com a pergunta.
        sem_ponto = isinstance(carrinho, Mapping) and (
            bool(carrinho.get("ponto_em_falta"))
            # KAM-682: nem um que passa o valor maximo de um pedido. O COM recusava-o.
            or bool(carrinho.get("acima_do_maximo"))
            # KAM-395: nem sem se saber como e para onde vai, pela mesma razao.
            or entrega_em_falta(deps, carrinho) is not None
        )
        # KAM-400: o toque no meio de pagamento confirma o carrinho que cita. Sem meio nenhum
        # tambem nao se confirma, pela razao do ponto.
        do_meio = toque_no_meio(deps, estado)
        meios = meios_do_carrinho(deps, carrinho)
        cita_o_carrinho = (
            isinstance(carrinho, Mapping)
            and bool(carrinho.get("cart_id"))
            and (do_meio[1] if do_meio else botao.removeprefix(PREFIXO_DE_CONFIRMACAO))
            == carrinho["cart_id"]
            and (do_meio is not None or botao.startswith(PREFIXO_DE_CONFIRMACAO))
        )
        esta_valido = (
            isinstance(carrinho, Mapping)
            and float(carrinho.get("expira_at", 0)) > deps.relogio()
        )
        if no_estagio and cita_o_carrinho and esta_valido and not sem_ponto and meios != ():
            por_dizer = await antes_da_encomenda(deps, estado)
            if por_dizer is not None:
                return por_dizer
            if do_meio is None and len(meios or ()) > 1:
                # O prazo volta ao principio: quem esta a escolher ainda quer o carrinho.
                return {
                    "avisos": _avisos_com(estado, MEIO_POR_ESCOLHER),
                    "cart": dict(carrinho, expira_at=deps.relogio() + deps.ttl_do_carrinho_s),
                }
            return {}
        if cita_o_carrinho and carrinho.get("draft_gasto") == estado["turn_id"]:
            # KAM-283. **O mesmo turno, repetido**: o *job* volta a fila quando o
            # envio falha, e o `create_order` deste `turn_id` ja correu. Segue, e as
            # duas idempotencias (a da TLS pelo `cart_id`, a do COM pela intencao)
            # devolvem a encomenda que nasceu. Recusar dizia ao cliente que a
            # confirmacao nao valia, e a recompra dava a segunda encomenda. Um toque
            # novo no mesmo botao e outro `turn_id`, e continua recusado.
            return {}
        # KAM-220. O botao `confirm:{oferta}` do orcamento oferecido no turno
        # anterior: as mesmas duas perguntas — cita-o, e esta dentro da validade.
        # O contacto e o turno sao os do `Confirmation` que o `quote_request`
        # constroi, e o passo 4 confronta-os.
        oferecido = estado.get("orcamento_oferecido")
        if (
            isinstance(oferecido, Mapping)
            and oferecido.get("oferta")
            and botao == f"{PREFIXO_DE_CONFIRMACAO}{oferecido.get('oferta')}"
            and float(oferecido.get("expira_at", 0)) > deps.relogio()
        ):
            return {"orcamento_oferecido": dict(oferecido, tocado_em=estado["turn_id"])}
        if no_estagio and esta_valido:
            # KAM-290. **Ha um carrinho valido a espera, e o botao nao e o dele**:
            # e o de uma mensagem anterior. O botao velho e recusado, e o carrinho
            # que esta a espera fica — o `stage` continua em `awaiting_confirm`, e
            # mostra-se outra vez, com o total e o botao revalidados no COM. Largar
            # o `stage` aqui recusava tambem o botao do carrinho novo.
            #
            # **Nao reabre o duplo toque**: um segundo toque no botao que ja criou
            # a encomenda encontra `awaiting_payment` (o `create_order` muda-o, no
            # mesmo passo em que gasta o rascunho), e cai na recusa de baixo.
            return await com_o_que_falta_saber(
                deps, estado, await _o_carrinho_outra_vez(deps, estado, STALE_CONFIRMATION)
            )
        # O `stage` volta a `browsing`: sem isso, um segundo toque encontrava
        # `awaiting_confirm` outra vez e o unico obstaculo passava a ser o
        # `cart_id` — e dois toques no **mesmo** botao citam o mesmo carrinho.
        ja_registado = (PEDIDO_JA_REGISTADO,) if cita_o_carrinho and carrinho.get("draft_gasto") else ()
        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION, *ja_registado), "stage": "browsing"}

    return no


def create_order(deps: Dependencias):
    """Linhas 25 e 26: a tool `money`, com o botao que o cliente tocou."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        carrinho = estado.get("cart") or {}
        confirmacao = Confirmation(
            # **O botao que o cliente tocou, e nao um reconstruido do carrinho.**
            # Reconstrui-lo fazia o passo 4 do `invoke` comparar o `cart_id`
            # consigo mesmo e dar sempre verdadeiro — a verificacao da
            # confirmacao ficava decorativa, que e o pior defeito possivel numa
            # tool `money`.
            botao=_botao_do_turno(estado),
            contact_id=estado["contact_id"],
            turn_id=estado["turn_id"],
        )
        # **O mesmo rascunho do turno do carrinho, lido do *checkpoint*.** E isto
        # que faz do duplo toque uma encomenda: o `draft_id` e a `draft_version`
        # sao os que o `cart_build` guardou, pelo que a `intent_key` que o COM
        # deriva e a mesma — e a segunda chamada encontra o recibo da primeira.
        # Derivar aqui um rascunho novo era dar a cada re-execucao do no uma
        # intencao nova, que e exactamente o defeito que o §6.3 fecha.
        rascunho = {
            "draft_id": carrinho.get("draft_id"),
            "draft_version": carrinho.get("draft_version"),
            # Com a flag desligada a meio de um carrinho, vale o levantamento: o total deixa de bater
            # certo, e o COM recusa em vez de criar uma entrega que ja nao se faz.
            "entrega_modo": carrinho.get("entrega_modo") or LEVANTAMENTO,
            "linhas": tuple(carrinho.get("linhas") or ()),
            "total_esperado_minor": carrinho.get("total_minor"),
            # Com a flag desligada a meio de um carrinho, o ponto larga-se, como no `propor_linhas`.
            "levantamento_ponto_id": carrinho.get("levantamento_ponto_id") if deps.pontos else None,
        }
        if not deps.entrega:
            rascunho["entrega_modo"] = LEVANTAMENTO
        elif carrinho.get("entrega_zona_id"):
            for campo in ("entrega_zona_id", "entrega_esperada_minor", "morada_id"):
                rascunho[campo] = carrinho.get(campo)
        do_meio = toque_no_meio(deps, estado)
        meios = meios_do_carrinho(deps, carrinho) or ()
        if do_meio is not None:
            rascunho["meio_pagamento"] = do_meio[0]
        elif len(meios) == 1:
            rascunho["meio_pagamento"] = meios[0]  # KAM-400: o unico, que o resumo ja disse
        caida: list[Any] = []

        async def criar() -> Any:
            feito = await _invocar(
                deps,
                estado,
                "criar_pedido",
                {"cart_id": carrinho.get("cart_id", "")},
                confirmacao=confirmacao,
                chave=chave_do_turno(estado),
                rascunho=rascunho,
            )
            if _e_upstream(feito) and not feito.error.motivo:
                # Com o motivo (KAM-397) o COM respondeu: a encomenda nao nasceu.
                caida.append(feito)
            return feito

        resultado = await _com_retry(criar)
        por_saber = bool(carrinho.get("criacao_incerta"))
        if caida and not resultado.ok and deps.incertas is not None:
            # KAM-440. Pergunta-se ja, sem criar. Se existe, pedi-la outra vez devolve-a, com tudo o que
            # a confirmacao normal mostra.
            por_saber = True
            lida = await perguntar_ao_com(deps, estado)
            if lida is not None and lida.situacao == CRIADA:
                resultado = await criar()
        if (deps.varias_linhas or deps.incertas is not None) and caida and not resultado.ok:
            # KAM-392. A primeira volta pode ter criado a encomenda **e reservado o stock**, e
            # a segunda recebe entao `OUT_OF_STOCK` da propria reserva. Propor o carrinho outra
            # vez era pedir a segunda encomenda: trata-se como a queda que foi. Desde o KAM-451 o
            # COM devolve a que existe; isto cobre as janelas que ele deixa, escritas no ticket.
            resultado = caida[0]
        if not resultado.ok and resultado.error.motivo == MORADA_EM_FALTA:
            # KAM-395. A morada passou do prazo, ou a zona pede agora o bairro: comeca-se outra.
            escolha = {c: v for c, v in escolha_de(estado).items() if c in ("modo", "zona_id")}
            sem_morada = dict(carrinho, entrega=escolha)
            return await _o_carrinho_outra_vez(deps, dict(estado, cart=sem_morada), MORADA_POR_REPETIR)
        if not resultado.ok and resultado.error.motivo and resultado.error.motivo != TAXA_MUDADA:
            # KAM-397. O ponto foi desligado entre o resumo e o toque, ou nao se conseguiu ler. A
            # encomenda nao nasceu, e a proposta diz o que falta e pergunta outra vez.
            delta = await _o_carrinho_outra_vez(deps, estado)
            novo = delta.get("cart")
            if resultado.error.motivo in MOTIVOS_DO_MEIO:
                # KAM-400. O meio foi desligado entre a pergunta e o toque.
                return dict(delta, avisos=(MEIO_INDISPONIVEL, *delta["avisos"]))
            if not novo or novo.get("ponto_em_falta") or entrega_em_falta(deps, novo) is not None:
                return delta
            # O ponto ja se le, ou ja nao se pede: o botao volta, e diz-se que nada se registou.
            return dict(delta, avisos=(*delta["avisos"], PONTO_POR_LER))
        if not resultado.ok and _aviso_do_erro(resultado) == PRICE_CHANGED:
            # KAM-290. O preco mudou entre a proposta e a confirmacao: o §6.5
            # (`docs/tecnica/02`) manda «novo `propose_cart`». O carrinho
            # proposto outra vez leva o valor novo num *fact* deste turno e, se
            # o total mudou, um `cart_id` novo: o botao da mensagem antiga deixa
            # de o citar.
            delta = await _o_carrinho_outra_vez(deps, estado, PRICE_CHANGED)
            if any(a in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN) for a in delta["avisos"]):
                # A proposta caiu por `UPSTREAM_*` e a aresta 26 leva a
                # *handoff*: com o motivo, como o ramo de baixo.
                delta["handoff_motivo"] = MOTIVO_UPSTREAM
            return delta
        if (
            not resultado.ok
            and deps.varias_linhas
            and _aviso_do_erro(resultado) in (OUT_OF_STOCK, NOT_FOUND)
        ):
            # KAM-392. A *saga* recusa a encomenda inteira e nao diz por que linha. A
            # proposta diz: sai a que falta, e o cliente confirma o resto com outro botao.
            delta = await _o_carrinho_outra_vez(deps, estado, _aviso_do_erro(resultado))
            # KAM-391. O artigo ha, mas nao no ponto escolhido: a proposta ja diz isso, e as duas
            # frases desmentiam-se.
            sem_ponto = (delta.get("cart") or {}).get("ponto_em_falta") == PONTO_SEM_STOCK
            if sem_ponto or (delta.get("carrinho_do_turno") or {}).get("recusadas"):
                delta["avisos"] = tuple(
                    a for a in delta["avisos"] if a != _aviso_do_erro(resultado)
                )
            return delta
        if not resultado.ok and _aviso_do_erro(resultado) == LIMIT_EXCEEDED:
            # KAM-682. O limite desceu depois do resumo: se a proposta ja diz o valor, e o que se mostra.
            delta = await _o_carrinho_outra_vez(deps, estado)
            if (delta.get("cart") or {}).get("acima_do_maximo"):
                return delta
        if not resultado.ok:
            delta = {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
            if _e_upstream(resultado):
                anotado = await deixar_anotada(deps, estado)
                if anotado is not None:
                    # KAM-440. O evento volta a perguntar, e e ele que diz ao cliente como ficou, ou
                    # que passa a conversa a uma pessoa.
                    return {"avisos": _avisos_com(estado, ENCOMENDA_POR_CONFIRMAR), "cart": anotado}
                delta["handoff_motivo"] = MOTIVO_UPSTREAM
                # A encomenda pode ter nascido no COM sem o AGR o saber: o
                # carrinho fica marcado, e nao se propoe outra vez (KAM-290).
                if carrinho:
                    delta["cart"] = {**carrinho, "criacao_incerta": True}
            return delta
        # O `stage` passa a `awaiting_payment` **e o carrinho fica**: o `compose`
        # precisa do `total_fact_id` para mostrar o valor, e um segundo toque e
        # barrado pelo estagio e nao pela ausencia do carrinho.
        #
        # **E o rascunho fica marcado como gasto**, que e o que faz a recompra
        # funcionar: sem isto, a mesma frase outra vez na mesma conversa reusava
        # o `draft_id` e a `draft_version` — as linhas nao mudaram — e o COM
        # devolvia o recibo desta encomenda em vez de criar outra. Ver o
        # `rascunho_do_turno` para a medicao. **O carrinho inteiro fica**, com o
        # `cart_id` e o `total_fact_id`: o que se marca e o rascunho, nao o
        # carrinho, e e por isso que o duplo toque continua barrado pelo `stage`.
        return {
            "stage": "awaiting_payment",
            # O `turn_id` que o gastou, e nao `True`: e por ele que o `confirm_gate`
            # distingue a repeticao do mesmo turno de um toque novo.
            "cart": {
                **{c: v for c, v in carrinho.items() if c not in MARCAS_DA_DUVIDA},
                "draft_gasto": estado["turn_id"],
                # KAM-400: para o toque noutro meio da mesma pergunta mudar esta encomenda.
                **({"encomenda_id": resultado.data.get("order_id")} if deps.meios else {}),
            },
            # A marca do turno que cria: o `get_order_status` tambem devolve o
            # `order_id`, e uma pergunta pelo estado nao e um pedido registado.
            "draft": {
                "dados": {
                    **dict(resultado.data),
                    "pedido_criado": True,
                    # KAM-440: quem esperou por saber leva o numero.
                    **({"diz_o_numero": True} if por_saber and deps.incertas is not None else {}),
                    **_ficou_com(resultado.data, rascunho.get("meio_pagamento")),
                }
            },
            **_factos_da_criada(resultado, com_numero=por_saber and deps.incertas is not None),
            # KAM-640. «vou pagar logo», a seguir, e deste, e nao de outro que se viu antes.
            **(viu(deps, str(numero)) if deps.estado_da_conversa and (numero := resultado.data.get("numero_publico")) else {}),
        }

    return no


def _factos_da_criada(resultado: Any, *, com_numero: bool) -> dict[str, Any]:
    """Onde se levanta, e o numero do pedido se o cliente esteve a espera de saber dele (KAM-440)."""
    dados = resultado.data
    facts = tuple(_onde_se_levanta(resultado).get("facts") or ())
    if com_numero and dados.get("order_id") and dados.get("numero_publico"):
        lido_em = datetime.now(timezone.utc).isoformat()
        facts = (*facts, Fact(dados["order_id"], "order_number", dados["numero_publico"], lido_em))
    return {"facts": facts} if facts else {}


def _ficou_com(dados: Mapping[str, Any], pedido: str | None) -> dict[str, str]:
    """O meio da encomenda, se nao e o deste toque (KAM-400).

    A primeira tentativa criou-a e nao respondeu, e o cliente tocou entretanto noutro meio.
    """
    registado = dados.get("meio_pagamento")
    if pedido is None or registado not in MEIO_POR_EXTENSO or registado == pedido:
        return {}
    return {"ficou_com": registado}


def _onde_se_levanta(resultado: Any) -> dict[str, Any]:
    """As linhas do ponto, em *facts* deste turno (KAM-397).

    A `tool_idempotency` guarda os dados e nao os *facts*: num turno repetido refazem-se das
    linhas que a tool guardou, e a confirmacao sai com a mesma morada.
    """
    facts = tuple(resultado.facts)
    if not facts:
        ids = iter(range(1, 100))
        facts = factos_das_linhas(
            tuple(resultado.data.get("linhas_do_ponto") or ()), lambda: f"ponto{next(ids)}", ""
        )
    return {"facts": facts} if facts else {}


def _e_upstream(resultado: Any) -> bool:
    return bool(
        resultado.error is not None
        and resultado.error.codigo in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN)
    )
