"""A passagem a pessoa (`handoff_*`) e os rascunhos do concierge (`draft_*`).

O `handoff_prepare`/`handoff_wait`/`handoff_close` delegam numa porta
`HandoffService`, com os efeitos idempotentes por `handoff_id` do §11.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from kamba_core.id_estavel import id_estavel
from langgraph.types import interrupt

from ...concierge.maquina import MOTIVOS
from ...concierge.portas import ConciergeSemServicoError
from ...handoff.portas import ConversaPausadaPelaPlataforma, HandoffIndisponivel
from ...nota_do_colega import frase_do_motivo
from ...saida import CANAL_PAINEL, PREFIXO_DO_NAO_RECEBI, canal_do_turno
from ...tls.erros import NOT_FOUND
from ...tls.saida_da_encomenda import TEXTOS_DA_ENTREGA_FEITA
from .apoio import (
    Dependencias,
    MOTIVO_PEDIDO,
    MOTIVO_PERIGO,
    MOTIVO_RECLAMACAO,
    MOTIVO_SENSIVEL,
    _botao_do_turno,
    _resposta_estatica,
)
from .arestas import VERSAO_DO_GRAFO
from .cancelamento import para_o_colega
from .encomendas import pedidos_para_o_colega, registar_se_recebeu
from .envio import com_apresentacao
from .leitura import _texto_a_tratar
from .linhas import carrinho_vivo
from .textos import (
    MSG_ALTERNATIVAS,
    MSG_DEGRADADO,
    MSG_HUMANO_A_CAMINHO,
    MSG_LIGUE_PARA_O_111,
    MSG_PERIGO,
    MSG_PERIGO_SEM_COLEGA,
    MSG_SEM_PESSOA_NO_PAINEL,
)


def _handoff_id(estado: Mapping[str, Any]) -> str:
    """`id_estavel("handoff", thread_id:turn_id)` — estavel entre re-execucoes (§11).

    KAM-333, decisao 1A do fundador (2026-12-14). A semente e o `turn_id`, o id
    da mensagem do cliente que disparou o pedido: imutavel, e o mesmo em cada
    repeticao do *job*, e outro em cada mensagem nova. Era `thread_id:handoff_seq`,
    e o contador do *checkpoint* repetia-se (o `estado_inicial` antes do #427, os
    30 dias de retencao do *checkpoint* contra uma `handoffs` que fica mais tempo):
    o id caia numa passagem ja fechada e o HND respondia 503. O `handoff_seq`
    continua a contar passagens, mas ja nao entra no id.
    """
    return id_estavel("handoff", f"{estado['thread_id']}:{estado['turn_id']}")


#: O que o cliente le quando a conversa passa a um colega. No assunto sensivel o 111 vem no fim
#: (KAM-607): esse texto nao sai para o modelo, por privacidade, e ninguem pergunta se la ha perigo.
_A_CAMINHO: Final = {MOTIVO_PERIGO: MSG_PERIGO, MOTIVO_SENSIVEL: f"{MSG_HUMANO_A_CAMINHO} {MSG_LIGUE_PARA_O_111}"}


def handoff_prepare(deps: Dependencias):
    """Linhas 36 e 37: abre o *handoff*, idempotente por `handoff_id` (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        hid = _handoff_id(estado)
        if canal_do_turno(estado) == CANAL_PAINEL:
            # KAM-526. So o dono escreve pelo painel. A frase da passagem sai pelo WhatsApp e quem responde fala no
            # Chatwoot: ele nao via nenhuma das duas, e ficava sem ninguem e sem o Assistente.
            texto = MSG_PERIGO_SEM_COLEGA if estado.get("handoff_motivo") == MOTIVO_PERIGO else MSG_SEM_PESSOA_NO_PAINEL
            return {**_degradado(estado, hid, compor=False), **_resposta_estatica(texto)}
        motivo = str(estado.get("handoff_motivo") or MOTIVO_PEDIDO)
        nao_recebeu, retomar = None, None
        mensagem = _A_CAMINHO.get(motivo, MSG_HUMANO_A_CAMINHO)
        if motivo == MOTIVO_RECLAMACAO and (botao := _botao_do_turno(estado)).startswith(PREFIXO_DO_NAO_RECEBI):
            # KAM-675. Regista-se antes de tudo, tambem sem atendimento ligado, e passa-se na mesma se nao ficar
            # registado. Repetir o *job* grava o mesmo.
            numero = botao.removeprefix(PREFIXO_DO_NAO_RECEBI)
            feito = await registar_se_recebeu(deps, estado, numero, False)
            if feito == NOT_FOUND:
                motivo = MOTIVO_PEDIDO  # o pedido nao e deste cliente: nao e queixa desta loja, nem se diz o numero
                estado = {**estado, "handoff_motivo": motivo}
            else:
                mensagem = TEXTOS_DA_ENTREGA_FEITA["nao_recebi" if feito else "nao_recebi_por_registar"]
                nao_recebeu = f"O cliente diz que não recebeu o pedido {numero}{', que a loja marcou como entregue' if feito else ''}."
                retomar = botao if feito else None
        if deps.hnd is None:
            return _degradado(estado, hid, retomar=retomar)
        nota = await _nota(deps, estado, nao_recebeu)
        try:
            referencia = deps.hnd.abrir(
                handoff_id=hid,
                tenant_id=estado["tenant_id"],
                contact_id=estado["contact_id"],
                conversation_id=estado["conversation_id"],
                motivo=motivo,
                resumo=nota,
                # O texto que o HND envia, com a apresentacao do criterio 8 se for
                # a primeira mensagem: so o AGR sabe se e (KAM-333).
                mensagem=com_apresentacao(deps, estado, mensagem),
            )
        except ConversaPausadaPelaPlataforma:
            # KAM-333, decisao 3A: a pausa resultou e o anfitriao do HND avisa o
            # cliente. Sem rascunho, o `send` nao envia: a mensagem da plataforma
            # e a unica que sai.
            return _degradado(estado, hid, compor=False)
        except HandoffIndisponivel:
            # O §11: `HandoffUnavailable` -> `degraded` -> aresta 37 -> `send`.
            # Sem pausa (sem porta de modos), a conversa continua em `bot` e o
            # aviso e este.
            return _degradado(estado, hid, retomar=retomar)
        # KAM-333, criterio 5 (decisao do fundador de 2026-12-10, opcao A): a
        # mensagem «humano a caminho» sai do anfitriao do HND, sem `doBot`,
        # depois de a passagem ser aceite (`hnd_servidor.ts`). Daqui saia como
        # bot numa conversa ja em `humano`, e o guarda do §10.2 calava-a.
        # O `handoff_seq` conta as passagens da conversa; o id ja nao depende
        # dele (decisao 1A, ver `_handoff_id`).
        return {
            "handoff": {
                "id": hid,
                "external_id": referencia,
                "status": "waiting",
                "motivo": motivo,
            },
            "handoff_seq": int(estado.get("handoff_seq") or 0) + 1,
            **_queda_entregue(estado),
        }

    return no


def _queda_entregue(estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-459: uma passagem acaba com a queda do carrinho, menos para o turno que se repete.

    Apaga-la aqui fazia a repeticao do mesmo *job* recomecar a contagem, e dizer «daqui a
    pouco» a quem ja estava entregue. O `cart_build` ignora-a a partir do turno seguinte.
    """
    queda = estado.get("queda_do_carrinho")
    return {"queda_do_carrinho": dict(queda, entregue_em=estado["turn_id"])} if queda else {}


def _degradado(
    estado: Mapping[str, Any], hid: str, *, compor: bool = True, retomar: str | None = None
) -> dict[str, Any]:
    """O ramo `degraded` da linha 37, com a mensagem que o `send` leva.

    O `handoff_seq` sobe tambem aqui (achado 9 do KAM-034), para contar a
    passagem tentada. A propriedade que o achado protegia — o pedido seguinte
    nao bater na linha que o `openHandoff` deixou — e hoje do `_handoff_id`:
    outra mensagem, outro id (KAM-333, decisao 1A). Dentro da repeticao do
    mesmo *job* o `turn_id` e o mesmo, e o id tambem.

    `retomar` e o «Não recebi» que ficou registado sem chegar a uma pessoa (KAM-675): o botao volta a tentar.
    """
    texto = MSG_PERIGO_SEM_COLEGA if estado.get("handoff_motivo") in _A_CAMINHO else MSG_DEGRADADO
    if retomar:
        texto = TEXTOS_DA_ENTREGA_FEITA["nao_recebi_sem_colega"]
    resposta = _resposta_estatica(texto) if compor else {"draft": None}
    if compor and retomar:
        resposta["draft"]["botoes"] = (retomar,)
    resposta["handoff"] = {"id": hid, "status": "degraded"}
    resposta["handoff_seq"] = int(estado.get("handoff_seq") or 0) + 1
    resposta.update(_queda_entregue(estado))
    return resposta


async def _nota(deps: Dependencias, estado: Mapping[str, Any], abre: str | None = None) -> str:
    """A nota que o colega le ao abrir a conversa (§11, `summarise(state)`), em frases (KAM-509).

    **Sem o texto do cliente.** O que o colega precisa de saber e porque foi
    chamado e em que ponto estao os pedidos; o conteudo esta no Chatwoot, que e
    onde ele o vai ler. Copiar a mensagem para aqui era passar texto do cliente
    por um campo que o §6.4 nao cobre.
    """
    motivo = str(estado.get("handoff_motivo") or MOTIVO_PEDIDO)
    if estado.get("persona") == "dono":
        # Quem fala e o dono: nenhuma das frases sobre «o cliente» lhe serve.
        if motivo == MOTIVO_PEDIDO:
            return "O dono da loja pediu, no assistente, para falar com uma pessoa."
        if motivo == MOTIVO_PERIGO:
            return frase_do_motivo(motivo).replace("o cliente", "o dono da loja")
        return "O assistente não conseguiu responder ao dono da loja."
    linhas = [abre or frase_do_motivo(motivo)]
    # KAM-220: a referencia `ORC-…` do «aceito», para o dono saber que proposta se aceitou.
    orcamento = estado.get("orcamento")
    if isinstance(orcamento, Mapping) and orcamento.get("referencia"):
        linhas.append(f"Orçamento: {orcamento['referencia']}.")
    # KAM-460: a referencia do pedido que o cliente quis cancelar, e que continua registado.
    cancelar = para_o_colega(estado, deps.relogio())
    if cancelar is not None:
        linhas.append(cancelar)
    if estado.get("vertical") == "vendedor":
        linhas.extend(await pedidos_para_o_colega(deps, estado))
        if carrinho_vivo(deps, estado) is not None:
            linhas.append("Tem artigos no carrinho, ainda por pedir.")
    return "\n".join(linhas)


def handoff_wait(deps: Dependencias):
    """Linha 38: **so** o `interrupt`, na primeira linha e sem `try/except` (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # **Primeira instrucao, e nada antes dela.** Na retoma o no reinicia do
        # principio: um efeito antes do `interrupt` corria duas vezes, e e o
        # defeito 6 do §7.1 que este par de nos existe para corrigir.
        #
        # O `from langgraph.types import interrupt` estava **aqui** e subiu para
        # o topo do modulo (KAM-034): um `import` nao e um efeito, mas era uma
        # instrucao antes do `interrupt`, e a politica AST do criterio 2 passava
        # a precisar de uma excepcao para o deixar passar. Uma regra que nasce
        # com excepcao nao e a regra, e este ficheiro ja importa o LangGraph de
        # qualquer maneira — pelo `estado.py`, que traz o `add_messages`.
        desfecho = interrupt(
            {
                "handoff_id": (estado.get("handoff") or {}).get("id"),
                "motivo": estado.get("handoff_motivo") or MOTIVO_PEDIDO,
            }
        )
        anterior = dict(estado.get("handoff") or {})
        resultado = desfecho.get("outcome") if isinstance(desfecho, Mapping) else desfecho
        return {"handoff": dict(anterior, status="resumed", outcome=resultado)}

    return no


def handoff_close(deps: Dependencias):
    """Linha 39: fecha o *handoff*; no `timeout` manda as alternativas (§11)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        handoff = dict(estado.get("handoff") or {})
        if handoff.get("outcome") == "timeout":
            await deps.saida.enfileirar(
                estado, MSG_ALTERNATIVAS, chave=f"{handoff.get('id')}:timeout"
            )
        return {"stage": "done"}

    return no


def draft_prepare(deps: Dependencias):
    """Linha 40: grava o rascunho e publica-o ao operador. Idempotente.

    E o irmao do `handoff_prepare`: **todos os efeitos sao idempotentes por
    `draft_id`**, porque o *worker* pode falhar a meio e repetir o no. O
    `draft_id` e `sha256(thread_id:turn_seq)` e sai do estado, nao de um contador
    deste processo — uma repeticao do *job* recalcula o **mesmo** valor.

    **Nao envia nada ao cliente, em nenhum caminho.** Nem quando o HND esta em
    baixo: uma mensagem de degradacao e uma mensagem, e o criterio 1 conta zero
    mensagens sem decisao. Ver a nota do `concierge/portas.py`.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        concierge = dict(estado.get("concierge") or {})
        rascunho = estado.get("draft") or {}
        texto = str(rascunho.get("texto") or "")
        turn_seq = int(estado.get("turn_seq") or 0)

        if deps.rascunho is None:
            # **Levanta, e nao interrompe.** Sem servico nao ha linha gravada, e
            # um `interrupt()` sem linha deixa a conversa morta em definitivo —
            # a razao completa esta no `ConciergeSemServicoError`. O turno falha,
            # a mensagem fica na fila, e **nao sai mensagem nenhuma**.
            raise ConciergeSemServicoError(
                "a politica `concierge` esta activa neste tenant e o "
                "`ServicoDeRascunho` nao esta ligado ao grafo"
            )

        aberto = deps.rascunho.abrir(
            tenant_id=estado["tenant_id"],
            thread_id=estado["thread_id"],
            turn_seq=turn_seq,
            turn_id=str(estado.get("turn_id") or ""),
            graph_version=VERSAO_DO_GRAFO,
            contact_id=estado["contact_id"],
            conversation_id=estado["conversation_id"],
            texto=texto,
            motivos=MOTIVOS,
            # KAM-377, D3: o operador ve a pergunta a que o rascunho responde.
            pergunta=_texto_a_tratar(estado),
        )
        return {
            "concierge": dict(
                concierge,
                draft_id=aberto.draft_id,
                estado="pendente",
                publicado=aberto.publicado,
            )
        }

    return no


def draft_wait(deps: Dependencias):
    """Linha 41: **so** o `interrupt`, na primeira linha e sem `try/except`.

    A mesma politica AST do `handoff_wait` (KAM-034, criterio 2) corre sobre este
    no — o `verificar` do `politica_ast.py` recebe o nome do no, pelo que nao
    houve regra nova a escrever.

    Na retoma o no reinicia do principio: um efeito antes do `interrupt` corria
    duas vezes.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        # **Primeira instrucao, e nada antes dela.**
        decidido = interrupt(
            {
                "draft_id": (estado.get("concierge") or {}).get("draft_id"),
                "texto": (estado.get("draft") or {}).get("texto"),
                "motivos": list(MOTIVOS),
            }
        )
        concierge = dict(estado.get("concierge") or {})
        rascunho = dict(estado.get("draft") or {})

        if isinstance(decidido, Mapping):
            decisao = decidido.get("decisao")
            editado = decidido.get("texto")
            livre = bool(decidido.get("numero_livre"))
        else:  # pragma: no cover — corpo de retoma ilegivel
            decisao, editado, livre = None, None, False

        delta: dict[str, Any] = {
            "concierge": dict(
                concierge,
                decisao=decisao,
                estado="decidido" if decisao else "pendente",
                numero_livre=livre,
            )
        }
        # **O texto editado substitui o rascunho**, e e por isso que o `send`
        # nao precisa de saber que houve edicao: ele envia o `draft.texto`, que
        # e agora o do operador. Guardar os dois no estado dava duas fontes para
        # a mesma mensagem e um `if` em quem envia.
        if decisao == "editado" and isinstance(editado, str) and editado.strip():
            delta["draft"] = dict(rascunho, texto=editado)
        return delta

    return no
