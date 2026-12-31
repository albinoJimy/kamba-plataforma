"""Correr um turno: a secção critica do AGR (KAM-025 criterios 2, 4 e 6).

E o `handle(job)` do esqueleto de codigo do bloco do ticket, com o que ele
deixa implicito escrito por extenso:

    admissao (ritmo, vaga do tenant)        <- admissao.py, antes da tranca
    fila por `thread_id`, coalescencia      <- aqui
    async with trancas.tomar(thread_id):    <- trancas.py
        palavra = ler_palavra(...)          <- consultas.py, contra a base
        se o humano tem a palavra: HND      <- criterio 6
        senao: grafo.ainvoke(estado_inicial) <- KAM-027/KAM-031

## Este modulo nao conhece grafo nenhum

O `grafos` e uma porta: uma funcao que recebe a invocacao e devolve algo com
`ainvoke(estado, config)`. O AgentRegistry e o KAM-027 e o grafo do Vendedor e
o KAM-031; o que aqui esta e o sitio onde eles encaixam, e o «grafo de teste»
que o criterio 2 nomeia e exactamente isso — uma porta com um duplo.

Mesma regra para o `hnd` (reencaminhar) e para o `outbound` (enviar com chave
de idempotencia): portas. O Outbound real e o KAM-015 e o HND e o KAM-019; o
«(fake)» do criterio 4 esta no enunciado do proprio criterio.

## A fila e por conversa; a tranca e por `thread_id`. Sao chaves diferentes.

E a correccao mais importante que a revisao adversarial trouxe, e vale a pena
ver porque e que as duas chaves tem de ser diferentes.

O `thread_id` e `{tenant_id}:{contact_id}` — e **por contacto**, porque e o
`thread_id` do LangGraph (`docs/tecnica/02` §12). Mas a `conversations` e
`UNIQUE (tenant_id, contact_id, channel_id)` (revisao `0009`): o **mesmo
contacto em dois canais do mesmo tenant tem duas conversas e um so
`thread_id`**.

A primeira versao indexava a fila por `thread_id` e corria o lote com a
**primeira** invocacao: `ler_palavra(primeira)` e `estado_inicial(primeira)`.
Com duas mensagens de conversas diferentes do mesmo contacto a distarem menos de
1,5 s, elas coalesciam e a decisao da conversa A valia para a B — se a B
estivesse com um *handoff* em `waiting`, o turno entrava no grafo sobre ela
(invariante do §11 regra 4 violada, criterio 6), e a mensagem da B **perdia-se**,
porque o *shim* via 200 e completava o *job*.

Hoje a fila e indexada por `(thread_id, conversation_id)`: um lote nunca
atravessa conversas. **A tranca continua a ser por `thread_id`**, e isso e
deliberado: ela tem de travar os dois canais do mesmo contacto, senao dois turnos
corriam sobre o **mesmo** *thread* do LangGraph. Logo as duas conversas de um
contacto serializam entre si — pela tranca — e nunca se misturam num lote — pela
fila.

## A ordem de chegada, e ate onde ela e garantida

Dentro deste processo e garantida por **esta** fila, e nao pela tranca: o
`pg_try_advisory_lock` nao promete nada sobre a ordem em que os que esperam o
conseguem, e vinte corrotinas a tenta-lo davam vinte turnos em serie **em ordem
arbitraria** — que cumpre «0 execucoes sobrepostas» e falha «ordem de chegada
preservada». Por isso ha um dreno por conversa, com uma lista FIFO, e a tranca e
tomada **uma vez por lote**, pelo dreno.

**Entre processos nao e garantida, e fica dito.** Duas replicas do AGR com
mensagens da mesma `thread_id` serializam (a tranca e da base) mas podem
inverter a ordem. Fechar isso pedia uma fila por chave com dono unico, que o
`ADR-L004` pesou e recusou pela razao la escrita. No Piloto o caminho normal e
um *job* por mensagem numa fila que entrega por ordem; a inversao exige duas
mensagens da mesma conversa em voo em dois processos, e o que a torna inofensiva
e o `turn_id` ser o `wamid` — cada turno sabe de que mensagem e.

## A repeticao e a chave, e e aqui que o criterio 4 vive

Um turno que levante — ou um processo que morra a meio — deixa o *job* na fila,
e o turno **repete-se desde o inicio**. Nada neste modulo tenta adivinhar onde
ia: o que o torna seguro e o `idempotency_key = turn_id:seq` de
`InvocacaoDoAgente.chave_de_envio`, que da a **mesma** chave na segunda volta.
O `seq` conta dentro do turno e comeca em 0 em cada volta, de proposito: um
contador que sobrevivesse a repeticao dava chaves novas e o Outbound mandava a
mensagem duas vezes.
"""

from __future__ import annotations

import asyncio
import datetime
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final, Protocol

from .admissao import Admissao, Pendente
from .saida import AVISOS_ENTREGUES, CANAL_DO_TURNO, CANAL_PAINEL, INICIO_DO_TURNO
from .contexto import (
    MODO_DO_BOT,
    PERSONA_DONO,
    InvocacaoDoAgente,
    resposta_do_botao_do_painel,
    wamid_da_foto_do_painel,
)
from .estado import ENTRADA_SEM_TEXTO, estado_inicial
from .dados_do_cliente import MARCA_DOS_DADOS, TEXTOS_POR_GUARDAR
from .guardas.entrada import mensagem_do_cliente
from .moradas_de_entrega import MARCA_DA_MORADA, MORADAS_POR_GUARDAR
from .mensagens import (
    BotaoDoPainelNaoEncontradoError,
    FotoDoPainelNaoEncontradaError,
    LeituraDeMensagensPorLigarError,
    MensagemLida,
    MensagemNaoEncontradaError,
)
from .metricas import METRICA_DURACAO, METRICA_TURNOS, METRICAS
from .passos_do_turno import Passo, TurnoMedido, acabou, medir_turno, passo


@dataclass(frozen=True, slots=True)
class Palavra:
    """Quem tem a palavra numa conversa. O que `SQL_PALAVRA_DA_CONVERSA` le."""

    modo: str
    handoff_a_espera: bool

    @property
    def do_humano(self) -> bool:
        """`True` se o turno **nao** entra no grafo. Criterio 6.

        Duas condicoes, e basta uma: o modo nao e `bot` (`dono`, `humano` ou
        `pausada`), ou ha um *handoff* em `waiting`. E a invariante do
        `docs/tecnica/02` §11 regra 4 — «nunca se invoca o grafo com *input*
        novo num thread com `interrupt` pendente».

        O modo testa-se por **igualdade a `bot`** e nao por desigualdade aos
        outros tres, pela razao do criterio 5 do KAM-014: lista de permitidos,
        nao de proibidos. Um modo novo no dominio fecha a porta por omissao, que
        e o lado seguro de errar.
        """
        return self.modo != MODO_DO_BOT or self.handoff_a_espera


#: Os `wa_type` que nao pedem resposta (`docs/tecnica/01` §5.4: «ignorar com contagem»).
TIPOS_IGNORADOS = ("reaction", "sticker")


#: KAM-384, *proposta*, por calibrar. Uma imagem que chegue ate aqui depois do turno que respondeu a
#: outra e do mesmo album: guarda-se, e a resposta que o cliente acabou de ler vale para as duas.
#: Conta da primeira e nao se renova: na volta de 2026-12-26 a terceira de tres chegou 11,6 s depois.
INTERVALO_DO_ALBUM_S: Final = 30.0


def sem_nada_que_ler(invocacao: InvocacaoDoAgente) -> bool:
    """A mensagem nao diz ao grafo o que fazer: nem texto, nem toque, nem voz, nem foto do dono.

    So uma `text` traz `message_id` (KAM-232), e uma `image` com legenda (KAM-384). O resto entrava
    com a janela vazia, os nos liam nela a ultima frase escrita, e uma imagem com «quero uma camisa»
    no carrinho juntava outra.
    A foto do dono e do catalogo, tambem quando nao chegou (`dono/catalogo.py`). Uma localizacao
    pode ser a morada (KAM-395), e quem o sabe e o carrinho: decide-o o `ingest`.
    """
    if invocacao.message_id is not None or invocacao.type in ("interactive", "audio", "location"):
        return False
    return not (invocacao.type == "image" and invocacao.persona == PERSONA_DONO)


def turno_da_foto_do_painel(invocacao: InvocacaoDoAgente) -> bool:
    """O turno de uma foto do dono enviada pelo painel (KAM-243)?

    A forma que a admissao exige a credencial do painel: a persona `dono`, o
    `asset_id`, sem `message_id`, e o `wamid` `painel.{asset_id}.{envio}`. Uma foto do
    WhatsApp tem o `wamid` da Meta, e responde pelo WhatsApp como ate aqui.
    """
    asset_id = getattr(invocacao, "asset_id", None)
    return (
        asset_id is not None
        and invocacao.message_id is None
        and getattr(invocacao, "persona", None) == PERSONA_DONO
        and wamid_da_foto_do_painel(invocacao.wamid, asset_id)
    )


def turno_do_botao_do_painel(invocacao: InvocacaoDoAgente) -> bool:
    """O turno de um botao que o dono carregou no painel (KAM-526)? O `wamid` o diz."""
    return (
        invocacao.botao is not None
        and invocacao.message_id is None
        and invocacao.persona == PERSONA_DONO
        and resposta_do_botao_do_painel(invocacao.wamid) is not None
    )


class Grafo(Protocol):
    """O minimo de um grafo LangGraph de que o AGR depende."""

    async def ainvoke(self, estado: dict[str, Any], config: dict[str, Any]) -> Any: ...


class LoteMisturadoError(RuntimeError):
    """Um lote levava invocacoes de mais do que uma conversa.

    Nao pode acontecer: a fila e indexada por `(thread_id, conversation_id)`.
    Se acontecer, alguem mexeu na chave da fila sem mexer no que o lote assume,
    e o efeito seria a decisao de uma conversa aplicada a outra — com a
    mensagem da outra perdida, porque o *shim* ve 200 e completa o *job*.
    Levanta-se para que o *job* volte a fila em vez de a mensagem desaparecer.
    """


class GrafoNaoRegistadoError(RuntimeError):
    """Nao ha grafo para esta vertical, ou para esta *thread*.

    Desde o KAM-186 o processo liga as tres portas ao registo (`grafos.py`), e
    isto deixou de ser o estado do servico: e o de uma *thread* sem
    *checkpoint* ou com uma vertical que o registo nao tem. O que isto **nao**
    pode ser e um 200 a fingir que o turno correu, nem um 500 que ponha o BullMQ
    a repetir para sempre: a API responde 503 com `Retry-After`, que e «o turno
    nao corre agora e a mensagem fica na fila» — a mesma linha que o
    `docs/tecnica/02` §14 escreve para o checkpointer indisponivel.
    """


class VerticalRecusadaError(RuntimeError):
    """O `AgentRegistry.resolve` recusou a vertical: o turno nao corre e **nao repete**.

    E a resposta que o criterio 6 do KAM-027 fixou (`servico_indisponivel`),
    para um *tenant* sem o entitlement ou uma vertical que o registo nao tem.
    E configuracao e nao avaria — nenhuma das seis tentativas do *shim* a muda —,
    pelo que o turno acaba com o desfecho `servico_indisponivel` e a rota
    responde 200. Leva o `motivo` da lista fechada do §3.26; o alerta ja foi
    contado pelo `resolve`.
    """

    def __init__(self, motivo: str) -> None:
        super().__init__(motivo)
        self.motivo = motivo


class SaidaPorLigarError(RuntimeError):
    """O grafo quis responder e nao ha Outbound a que o AGR fale (KAM-186).

    A rota responde 503 `saida_por_ligar` com `Retry-After`: o turno nao
    acabou, o *checkpoint* fica com o `send` por correr, e o *job* volta a fila
    em vez de completar com a resposta perdida. Ver o `SaidaPorLigar` de
    `grafos.py`.
    """


#: O desfecho de um turno cuja vertical o registo recusou. E o identificador da
#: resposta estatica do criterio 6 do KAM-027, e nao um segundo nome para ela.
DESFECHO_SERVICO_INDISPONIVEL = "servico_indisponivel"


async def recorte_da_entrada(grafo: Any, config: dict[str, Any], janela: list[Any]) -> list[Any]:
    """Os `RemoveMessage` que fazem a entrada do turno caber na janela (KAM-338).

    **O recorte do `ingest` chega tarde para a primeira gravacao do turno.** O
    LangGraph aplica a entrada e grava um *checkpoint* (o passo do `__start__`)
    antes de o `ingest` correr: o estado guardado no fim do turno anterior
    (`JANELA_MAXIMA`, a resposta incluida) mais as mensagens novas passava o
    tecto, o `aput` levantava `JanelaExcedidaError` e, a partir da 11.a troca,
    nenhuma conversa guardava estado — medido em *staging* a 2026-12-10, com o
    carrinho a esquecer o artigo de um turno para o outro.

    Le o estado guardado e devolve a remocao das mais antigas que excedem, para
    irem **na propria entrada**, a frente das novas. O recorte do `ingest`
    continua a ser o que deixa lugar para a resposta.
    """
    # Um duplo de ensaio sem `aget_state` nao tem checkpointer: nada a recortar.
    # Em producao o grafo vem no `_GrafoDoTurno`, que o delega (KAM-338).
    ler = getattr(grafo, "aget_state", None)
    if ler is None or not janela:
        return []
    from langchain_core.messages import RemoveMessage

    from .checkpointer import JANELA_MAXIMA

    atual = await ler(config)
    guardadas = list((getattr(atual, "values", None) or {}).get("messages") or ())
    # shortcut: um lote coalescido com `JANELA_MAXIMA` mensagens ou mais nao
    # cabe nem com todas as guardadas removidas, e o `aput` levanta; com o ritmo
    # de 20 por minuto e a coalescencia de 1,5 s nao se mediu, revê-se se o
    # `agr_coalesced_total` mostrar lotes acima de 10.
    excesso = len(guardadas) + len(janela) - JANELA_MAXIMA
    if excesso <= 0:
        return []
    return [RemoveMessage(id=m.id) for m in guardadas[:excesso] if getattr(m, "id", None)]


def sem_grafos(_invocacao: InvocacaoDoAgente) -> Grafo:
    """A porta `grafos` que levanta sempre. **Nao e a do processo.**

    Era a omissao do AGR ate ao KAM-186, que liga as tres portas ao registo de
    verticais (`grafos.py`). Fica para as baterias que medem a outra direccao
    de cada porta — com ela no lugar da resolucao, o mesmo pedido volta a 503 —
    e e a mutacao que a `agr_unit` devolve ao `__main__` para provar que o
    ensaio da ligacao morde.
    """
    raise GrafoNaoRegistadoError("grafo_nao_registado")


#: Quanto o turno espera pela libertacao das propostas da janela (KAM-221,
#: *proposta*). E o tecto de uma ida a base e de uma chamada ao Outbound; o
#: turno do cliente nao fica preso a mais do que isto.
PRAZO_DA_LIBERTACAO_S: float = 10.0


@dataclass(frozen=True, slots=True)
class DesfechoDoTurno:
    """O que aconteceu. O `desfecho` e um dos `DESFECHOS` de `metricas.py`."""

    desfecho: str
    turn_id: str
    coalescidos: int = 0


class ExecutorDeTurnos:
    """A fila por `thread_id`, a tranca e o que corre dentro dela."""

    def __init__(
        self,
        trancas: Any,
        ler_palavra: Callable[[InvocacaoDoAgente], Awaitable[Palavra | None]],
        grafos: Callable[[InvocacaoDoAgente], Grafo | Awaitable[Grafo]],
        reencaminhar: Callable[[list[InvocacaoDoAgente]], Awaitable[None]],
        admissao: Admissao | None = None,
        relogio: Callable[[], float] = time.monotonic,
        substituir_rascunhos: Callable[[str], Awaitable[int]] | None = None,
        ler_mensagem: Callable[[InvocacaoDoAgente], Awaitable[MensagemLida | None]]
        | None = None,
        ao_cliente_escrever: Callable[[InvocacaoDoAgente], Awaitable[Any]] | None = None,
        ler_foto_do_painel: Callable[[InvocacaoDoAgente], Awaitable[bool]] | None = None,
        ler_botao_do_painel: Callable[[InvocacaoDoAgente], Awaitable[bool]] | None = None,
        separar_dados: Callable[[Any, str, list[str]], tuple[bool, ...]] | None = None,
        segunda_pessoa: Callable[[InvocacaoDoAgente, str], Awaitable[bool]] | None = None,
        separar_morada: Callable[[Any, str, list[str]], tuple[bool, ...]] | None = None,
        ao_acabar: Callable[[InvocacaoDoAgente, Any], Awaitable[None]] | None = None,
        comprovativos: Callable[[list[InvocacaoDoAgente], dict[str, str]], Awaitable[Any]] | None = None,
        hora: Callable[[], float] = time.time,
        escrever_os_passos: Callable[[TurnoMedido], None] | None = None,
    ) -> None:
        # KAM-612. Quanto demorou cada passo. `None` com a flag desligada, e nada se mede.
        self._escrever_os_passos = escrever_os_passos
        # KAM-402. O «Já paguei», e o ficheiro que o cliente manda para um pagamento: um `Tratado`
        # do `verticais/vendedor/comprovativo_do_cliente.py`. **Levanta** se a base falhar, e o turno repete-se.
        self._comprovativos = comprovativos
        # KAM-416. Recebe o estado com que o grafo acabou, ainda dentro da tranca da conversa, e
        # **nao levanta**: a resposta ja saiu. `None` com a flag desligada.
        self._ao_acabar = ao_acabar
        # KAM-384. A hora do relogio, e nao o `relogio`: vai ao *checkpoint*, e outra replica le-a.
        self._hora = hora
        # KAM-394. Quais dos textos do lote respondem a uma pergunta sobre os dados do cliente.
        # `None` com a flag desligada, e a janela fica como estava.
        self._separar_dados = separar_dados
        # KAM-395. O mesmo, para a morada de uma entrega.
        self._separar_morada = separar_morada
        self._trancas = trancas
        self._ler_palavra = ler_palavra
        self._grafos = grafos
        self._reencaminhar = reencaminhar
        self._admissao = admissao or Admissao()
        self._agora = relogio
        # KAM-114, criterio 5. Por omissao `None`: um AGR sem concierge ligado
        # nao tem rascunhos para substituir, e um `None` aqui **nao** desliga
        # barreira nenhuma — quem nao tem rascunhos pendentes nao tem o que
        # substituir. (E diferente do `deps.rascunho`, que com a politica activa
        # e uma configuracao errada e levanta.)
        self._substituir_rascunhos = substituir_rascunhos
        # KAM-223. A leitura da mensagem de texto pelo `message_id`
        # (`mensagens.LeitorDeMensagens`). Por omissao `None`, e isso **nao**
        # abre nada: um lote sem `message_id` nao a chama, e um com `message_id`
        # sem porta levanta `LeituraDeMensagensPorLigarError` — o turno nao corre
        # sem o texto que a invocacao diz ter.
        self._ler_mensagem = ler_mensagem
        # KAM-243. A leitura da foto de um turno do painel
        # (`mensagens.LeitorDeMensagens.foto_do_painel`). Por omissao `None`, e
        # um turno de foto do painel sem porta levanta: nao corre sem a prova
        # de que o contacto e o dono.
        self._ler_foto_do_painel = ler_foto_do_painel
        # KAM-526. A prova do botao do painel, pela mesma regra.
        self._ler_botao_do_painel = ler_botao_do_painel
        # KAM-221, criterio 2: a mensagem de um cliente abre-lhe a janela, e as
        # propostas de orcamento dele em `aguarda_janela` saem. `None` e um AGR
        # sem orcamento ligado, que nao tem propostas a espera.
        self._ao_cliente_escrever = ao_cliente_escrever
        # KAM-433: a mensagem de quem da a segunda confirmacao de um pagamento.
        # `None` com a `KAMBA_SEGUNDA_PESSOA` desligada: tudo segue para o grafo.
        self._segunda_pessoa = segunda_pessoa
        # A chave e `(thread_id, conversation_id)` e nao o `thread_id`: ver a
        # *docstring* do modulo. A da tranca continua a ser o `thread_id`.
        self._pendentes: dict[tuple[str, str], list[Pendente]] = {}
        self._drenos: dict[tuple[str, str], asyncio.Task] = {}

    async def _substituir_pendentes(self, thread_id: str) -> None:
        """O criterio 5 do KAM-114, com a porta por ligar como caso normal.

        **Uma falha aqui nao impede o reencaminhamento.** O cliente ja esta a
        falar com um humano, e deixar a mensagem na fila porque a substituicao
        de um rascunho falhou era trocar uma perda pequena (um rascunho que o
        prazo das 24 h fecha de qualquer maneira) por uma grande (a mensagem do
        cliente nao chega a ninguem). Conta-se no *log* de quem liga a porta.
        """
        if self._substituir_rascunhos is None:
            return
        try:
            await self._substituir_rascunhos(thread_id)
        except asyncio.CancelledError:
            raise
        except BaseException:  # noqa: BLE001 — ver docstring
            pass

    async def _mensagens_do_lote(
        self, lote: list[Pendente]
    ) -> tuple[list[Pendente], list[dict[str, str]], str | None, list[str]]:
        """As mensagens do lote, redigidas, e o que fica do lote depois de as ler.

        Devolve `(aceites, janela, canal, textos)`, com os textos crus pela ordem da janela, para
        o `_tirar_os_dados`: os pendentes que entram no grafo, as
        mensagens para a janela `messages` **pela unica via**
        (`guardas.mensagem_do_cliente`, com o `message_id` como `id`), e o canal
        da **ultima** mensagem lida — `None` se nenhuma se leu.

        **Uma invocacao cuja mensagem nao se encontra nao entra no grafo, e so
        ela.** O seu pedido recebe `MensagemNaoEncontradaError` (400
        `invocacao_invalida`) e sai do lote; as outras do mesmo lote correm. Uma
        recusa do lote inteiro levava com ela as mensagens legitimas que
        coalesceram ao lado, e o *shim* descartava-as com o 400. Uma invocacao
        sem `message_id` (do WhatsApp, uma que nao e `text`; desde o KAM-232 o
        CHR grava as `text`) entra como ate aqui, sem texto.

        **A foto do dono pelo painel responde pelo painel** (KAM-243). Nao traz
        `message_id` — a foto nao e texto, e a linha dela e a da `media_assets` —,
        pelo que nao ha mensagem lida que de o canal; e o `wamid` dela que o diz
        (`turno_da_foto_do_painel`). Sem isto, o «estou a preparar» e o resumo
        saiam pelo WhatsApp, a um dono que estava no painel e talvez fora da
        janela de 24 h.
        """
        aceites: list[Pendente] = []
        janela: list[dict[str, str]] = []
        canal: str | None = None
        textos: list[str] = []
        for pendente in lote:
            invocacao = pendente.invocacao
            if invocacao.message_id is None:
                if turno_da_foto_do_painel(invocacao):
                    # KAM-243, achado 1 da revisao: a foto tem de ser a que o
                    # painel guardou para esta conversa, e o contacto o dono —
                    # a prova que o turno de texto faz no `SQL_LER_MENSAGEM`.
                    if self._ler_foto_do_painel is None:
                        raise LeituraDeMensagensPorLigarError("foto_do_painel_por_ligar")
                    if not await self._ler_foto_do_painel(invocacao):
                        if not pendente.espera.done():
                            pendente.espera.set_exception(FotoDoPainelNaoEncontradaError())
                        continue
                    canal = CANAL_PAINEL
                elif turno_do_botao_do_painel(invocacao):
                    # KAM-526: so o botao que uma resposta do painel mostrou a este dono.
                    if self._ler_botao_do_painel is None:
                        raise LeituraDeMensagensPorLigarError("botao_do_painel_por_ligar")
                    if not await self._ler_botao_do_painel(invocacao):
                        if not pendente.espera.done():
                            pendente.espera.set_exception(BotaoDoPainelNaoEncontradoError())
                        continue
                    canal = CANAL_PAINEL
                aceites.append(pendente)
                continue
            if self._ler_mensagem is None:
                raise LeituraDeMensagensPorLigarError("mensagens_por_ligar")
            lida = await self._ler_mensagem(invocacao)
            if lida is None:
                if not pendente.espera.done():
                    pendente.espera.set_exception(MensagemNaoEncontradaError())
                continue
            aceites.append(pendente)
            janela.append(mensagem_do_cliente(lida.texto, invocacao.message_id))
            textos.append(lida.texto)
            canal = lida.canal
        return aceites, janela, canal, textos

    async def _tirar_os_dados(
        self,
        grafo: Any,
        config: dict[str, Any],
        turn_id: str,
        janela: list[dict[str, str]],
        textos: list[str],
    ) -> tuple[list[dict[str, str]], dict[str, str], dict[str, str]]:
        """A janela sem os dados do cliente nem a morada, e o que se tirou de cada, por `message_id`.

        KAM-394 e KAM-395. O que e dos dados nao se le como morada: a pergunta deles so se faz com
        a entrega completa, e por isso e a mais recente das duas.

        **Antes do `ainvoke`**, pela razao do `mensagem_do_cliente`: o LangGraph grava a entrada
        antes do primeiro no. Se o estado nao se ler, a excepcao sobe e o turno volta a fila:
        seguir era por na conversa o nome ou o NIF que aqui se tiram.
        """
        ler = getattr(grafo, "aget_state", None)
        quem_separa = (
            (MARCA_DOS_DADOS, self._separar_dados),
            (MARCA_DA_MORADA, self._separar_morada),
        )
        if ler is None or not textos or not any(separar for _, separar in quem_separa):
            return janela, {}, {}
        guardado = getattr(await ler(config), "values", None) or {}
        marcas: dict[int, str] = {}
        for marca, separar in quem_separa:
            if separar is None:
                continue
            por_ler = [i for i in range(len(textos)) if i not in marcas]
            sao = separar(guardado, turn_id, [textos[i] for i in por_ler])
            marcas.update({i: marca for i, e in zip(por_ler, sao, strict=True) if e})
        return (
            [
                mensagem_do_cliente(marcas[i], m["id"]) if i in marcas else m
                for i, m in enumerate(janela)
            ],
            {janela[i]["id"]: textos[i] for i, m in marcas.items() if m == MARCA_DOS_DADOS},
            {janela[i]["id"]: textos[i] for i, m in marcas.items() if m == MARCA_DA_MORADA},
        )

    async def _cliente_escreveu(self, invocacao: InvocacaoDoAgente) -> int:
        """O criterio 2 do KAM-221: a janela do cliente abriu.

        Corre **dentro da tranca da conversa e antes do grafo**, e as duas
        coisas importam. A tranca serializa duas mensagens seguidas do mesmo
        cliente, e a segunda ja encontra a proposta `enviado`; antes do grafo,
        porque o cliente respondeu ao «o seu orcamento esta pronto, responda para
        ver», e o valor tem de chegar antes da resposta do bot.

        **Uma falha aqui nao impede o turno**, pela razao do
        `_substituir_pendentes`: a proposta fica `aguarda_janela` e a mensagem
        seguinte do cliente tenta outra vez, com a mesma chave; perder o turno
        por isso era perder a mensagem do cliente.

        **E tem prazo** (`PRAZO_DA_LIBERTACAO_S`, achado 5 da revisao): uma
        base ou um Outbound pendurados prendiam o turno do cliente dentro da
        tranca da conversa. Passado o prazo o turno segue; o trabalho que ja
        estava a correr acaba noutro fio, e o que nao acabar fica para a
        mensagem seguinte.

        Devolve quantos avisos sairam ao dono (KAM-380), e zero quando nao o sabe.
        """
        if self._ao_cliente_escrever is None:
            return 0
        try:
            entregues = await asyncio.wait_for(
                self._ao_cliente_escrever(invocacao), PRAZO_DA_LIBERTACAO_S
            )
        except asyncio.CancelledError:
            raise
        except BaseException:  # noqa: BLE001 — ver docstring
            return 0
        return entregues if isinstance(entregues, int) else 0

    async def _do_mesmo_album(
        self, grafo: Any, config: dict[str, Any], invocacoes: list[InvocacaoDoAgente]
    ) -> bool:
        """So imagens guardadas, logo a seguir a uma que ja teve resposta (KAM-384).

        Le-se do *checkpoint*, que as replicas partilham: cada fotografia pode calhar a uma.
        shortcut: o que se responde fora do grafo («é um comprovativo») nao acaba o album, e um
        rascunho recusado conta como resposta; ate `INTERVALO_DO_ALBUM_S`, revê-se ao calibra-lo.
        """
        ler = getattr(grafo, "aget_state", None)
        if ler is None or any(i.asset_id is None for i in invocacoes):
            return False
        foto = await ler(config)
        guardado = foto.values or {}
        respondida_em = guardado.get("imagem_em")
        # A `thread_id` e do contacto, e ele pode escrever a loja por dois canais.
        if guardado.get("conversation_id") != invocacoes[0].conversation_id:
            return False
        # Com `next` por correr, o turno da outra morreu a meio e ela nao teve resposta; parado num
        # `interrupt`, a resposta e um rascunho a espera de quem o aprove (KAM-114), e serve as duas.
        return (
            respondida_em is not None
            and (not foto.next or bool(foto.interrupts))
            # O mesmo turno, entregue outra vez, nao pode voltar a contar o tempo.
            and (
                self._hora() - respondida_em <= INTERVALO_DO_ALBUM_S
                or guardado.get("turn_id") == invocacoes[0].turn_id
            )
        )

    async def _sem_as_da_segunda_pessoa(
        self,
        invocacoes: list[InvocacaoDoAgente],
        janela: list[dict[str, str]],
        textos: list[str],
    ) -> tuple[list[InvocacaoDoAgente], list[dict[str, str]], list[str]]:
        """O lote sem as mensagens que confirmaram um pagamento (KAM-433), ja respondidas.

        Os `textos` crus sao os da janela, pela mesma ordem, e saem com ela (KAM-394).

        **Sem engolir a falha**, ao contrario do `_cliente_escreveu`: a porta so levanta numa
        mensagem que confirma dinheiro, e entao o turno repete-se. As que ja se trataram neste
        lote nao se repetem: a porta conhece-as pela resposta que lhes deu.
        """
        if self._segunda_pessoa is None:
            return invocacoes, janela, textos
        escritos = {m["id"]: m["content"] for m in janela}
        tratadas = {
            i.message_id
            for i in invocacoes
            if i.message_id in escritos and await self._segunda_pessoa(i, escritos[i.message_id])
        }
        if not tratadas:
            return invocacoes, janela, textos
        return (
            [i for i in invocacoes if i.message_id not in tratadas],
            [m for m in janela if m["id"] not in tratadas],
            [t for m, t in zip(janela, textos, strict=True) if m["id"] not in tratadas],
        )

    async def _sem_os_comprovativos(
        self,
        invocacoes: list[InvocacaoDoAgente],
        janela: list[dict[str, str]],
        textos: list[str],
    ) -> tuple[list[InvocacaoDoAgente], list[dict[str, str]], list[str], str | None]:
        """O lote sem o que o `comprovativos` respondeu, e o botao da imagem que segue (KAM-402)."""
        if self._comprovativos is None or not invocacoes:
            return invocacoes, janela, textos, None
        escritos = {m["id"]: t for m, t in zip(janela, textos, strict=True)}
        tratado = await self._comprovativos(invocacoes, escritos)
        if tratado.declarado is not None and self._ao_acabar is not None:
            # O que o grafo deixava no estado depois de um «paguei» com o pedido dito (KAM-416).
            await self._ao_acabar(invocacoes[0], tratado.fim(invocacoes[0]))
        fora = {i.message_id for i in invocacoes if i.wamid in tratado.wamids}
        return (
            [i for i in invocacoes if i.wamid not in tratado.wamids],
            [m for m in janela if m["id"] not in fora],
            [t for m, t in zip(janela, textos, strict=True) if m["id"] not in fora],
            tratado.anexo,
        )

    async def correr(self, invocacao: InvocacaoDoAgente) -> DesfechoDoTurno:
        """Poe a invocacao na fila da **sua conversa** e espera pelo desfecho.

        A vaga do *tenant* ja foi tomada por quem chama (`api_interna.py`), e
        nao aqui: uma recusa por tecto tem de chegar ao chamador **antes** de a
        mensagem entrar numa fila, senao o 503 que devolve o *job* a fila nunca
        acontece e as mil mensagens de um *tenant* ficam a ocupar memoria deste
        processo.
        """
        pendente = Pendente(invocacao=invocacao, chegou_em=self._agora())
        chave = (invocacao.thread_id, invocacao.conversation_id)
        # O contador da fila abre **aqui** e nao no `_correr_lote`, e a diferenca
        # e o que o nome da metrica promete: `agr_queue_depth` e «turnos a
        # espera». Contado no `_correr_lote`, media os **lotes a correr** — com
        # um dreno por conversa e o tecto do *tenant* a 3, nunca passava de um
        # numero pequeno, e o `AGR_LIMIAR_DE_CONTRAPRESSAO` de 100 era
        # inalcancavel por construcao. A metrica dizia uma coisa e media outra.
        with self._admissao.na_fila():
            self._pendentes.setdefault(chave, []).append(pendente)
            self._arrancar_dreno(chave)
            return await pendente.espera

    def _arrancar_dreno(self, chave: tuple[str, str]) -> None:
        dreno = self._drenos.get(chave)
        if dreno is None or dreno.done():
            self._drenos[chave] = asyncio.create_task(self._drenar(chave))

    async def _drenar(self, chave: tuple[str, str]) -> None:
        """Corre lotes desta conversa ate a fila esvaziar.

        Um dreno por `(thread_id, conversation_id)`, e e ele que coalesce, que
        preserva a ordem de chegada de um lote, e que garante que um lote nunca
        atravessa conversas.

        **E a tranca que serializa, dentro do processo e entre processos** — e a
        frase que aqui estava («a tranca da base serializa entre processos e
        entre as conversas do mesmo contacto») estava **meia errada** e a
        revisao adversarial do KAM-034 mediu-a: os *advisory locks* de sessao
        sao contados e a `TrancaDeConversas` tem uma ligacao por processo, pelo
        que a tranca da base **nao** excluia dentro de um. O que salvava o turno
        era este dreno; o que nao salvava era quem nao passa por ele (a rota de
        retoma e a varredura dos prazos, que o KAM-034 acrescentou). Hoje a
        `TrancaDeConversas` tem um `asyncio.Lock` por `thread_id` a frente da ida
        a base, pelo que a afirmacao passa a ser verdadeira — ver a *docstring*
        do `trancas.py`.

        As duas continuam a ser precisas e nenhuma substitui a outra: a tranca
        exclui, o dreno coalesce e ordena.
        """
        thread_id = chave[0]
        try:
            while True:
                pendentes = self._pendentes.get(chave) or []
                if not pendentes:
                    break
                try:
                    lote, resto = self._admissao.coalescer(pendentes)
                    if resto:
                        self._pendentes[chave] = resto
                    else:
                        self._pendentes.pop(chave, None)
                except BaseException as erro:  # noqa: BLE001 — ver comentario
                    # Sem isto, uma excepcao **fora** do `_correr_lote` — na
                    # coalescencia, ou num contador de metrica a recusar — tinha
                    # dois modos de falha, os dois piores do que um erro: ou os
                    # pendentes ficavam em `_pendentes` e o `finally` abaixo
                    # ressuscitava o dreno, que rebentava outra vez, para sempre;
                    # ou saiam de `_pendentes` sem ninguem resolver os seus
                    # `Future`, e **todos os pedidos HTTP daquela conversa
                    # ficavam pendurados ate o `lockDuration` do shim expirar**.
                    # Falha-se o que estava na fila e larga-se.
                    self._pendentes.pop(chave, None)
                    self._falhar(pendentes, erro)
                    if isinstance(erro, asyncio.CancelledError):
                        raise
                    return
                with medir_turno(
                    self._escrever_os_passos,
                    lote[0].invocacao.turn_id,
                    fila_s=self._agora() - lote[0].chegou_em,
                ):
                    await self._correr_lote(thread_id, lote)
        finally:
            self._drenos.pop(chave, None)
            # Entre o `while` ver a fila vazia e o dreno sair, uma invocacao
            # nova pode ter chegado e visto um dreno ainda vivo — e ficava sem
            # ninguem a drena-la, pendurada no `await` para sempre. Fechar a
            # janela aqui, depois de o dreno se ter retirado do registo, e o
            # que a impede. Apanhado a pensar na corrida, nao a correr: o teste
            # `test_chegada_na_fronteira_do_dreno` reproduz a intercalacao.
            if self._pendentes.get(chave):
                self._arrancar_dreno(chave)

    async def _correr_lote(self, thread_id: str, lote: list[Pendente]) -> None:
        comecou = self._agora()
        invocacoes = [pendente.invocacao for pendente in lote]
        primeira = invocacoes[0]
        # **Um lote e de uma conversa so.** A decisao e o estado saem da
        # `primeira`, pelo que um lote que atravessasse conversas aplicava a
        # decisao de uma a outra — e a segunda mensagem perdia-se, porque o
        # *shim* ve 200. A fila ja garante isto pela chave; afirma-se aqui
        # porque uma invariante que so vive no indice de um dicionario e uma
        # invariante que a proxima pessoa nao ve.
        #
        # **`raise` e nao `assert`**: um `assert` desaparece com `python -O`, e
        # uma invariante que impede a perda de mensagens nao pode depender de
        # uma *flag* do interpretador.
        if any(
            invocacao.conversation_id != primeira.conversation_id
            or invocacao.thread_id != thread_id
            for invocacao in invocacoes
        ):
            raise LoteMisturadoError("lote_atravessou_conversas")
        marca_do_inicio = None
        marca_do_canal = None
        marca_dos_avisos = None
        # A invocacao de que o turno parte. E a `primeira`, salvo se a mensagem
        # dela nao se encontrar (KAM-223): ai e a primeira das que ficam.
        base = primeira
        try:
            async with self._trancas.tomar(thread_id):
                # KAM-224. O inicio do turno, para o `PreSendGuard` do KAM-018:
                # a resposta que este turno emitir leva-o, e uma pessoa que fale
                # depois dele suprime-a. Posto **antes** de ler a palavra, que e
                # o que o turno ve da conversa; os nos herdam-no (ver `saida.py`).
                marca_do_inicio = INICIO_DO_TURNO.set(
                    datetime.datetime.now(datetime.UTC)
                )
                # KAM-223. **As mensagens leem-se antes de se decidir pela
                # palavra**, e nao so no ramo do grafo: uma invocacao com um
                # `message_id` que nao se le (alheio, ou de um contacto que nao e
                # o dono) e recusada com `invocacao_invalida` em **todos** os
                # ramos. Lida so no ramo do grafo, numa conversa em `dono` ou
                # `humano` ia ao HND com 200 — o 400 dependia do modo da conversa.
                # O HND recebe so as invocacoes que ficam.
                with passo(Passo.LER_MENSAGENS):
                    aceites, janela, canal, textos = await self._mensagens_do_lote(lote)
                if not aceites:
                    # Todas as mensagens do lote foram recusadas: os pedidos ja
                    # tem a sua 400, e o turno nao corre em ramo nenhum.
                    raise MensagemNaoEncontradaError()
                lote = aceites
                invocacoes = [pendente.invocacao for pendente in aceites]
                base = invocacoes[0]
                if canal is not None:
                    # O canal da resposta: os nos herdam-no, e o
                    # `saida.canal_do_turno` le-o (`painel` ou `whatsapp`).
                    marca_do_canal = CANAL_DO_TURNO.set(canal)
                with passo(Passo.LER_PALAVRA):
                    palavra = await self._ler_palavra(base)
                if palavra is None:
                    # Zero linhas **nao** e «esta em `bot`». A conversa nao
                    # existe, foi apagada, ou o contexto de RLS e de outro
                    # tenant; nas tres, o turno nao entra no grafo.
                    desfecho = "sem_conversa"
                elif palavra.do_humano:
                    # KAM-114, criterio 5: **antes** de reencaminhar. O humano
                    # tomou a palavra (o *echo* do dono poe a conversa em `dono`,
                    # ou ha um `handoffs` em `waiting`), pelo que um rascunho a
                    # espera de aprovacao deixou de poder sair — marca-se
                    # `substituido` e o grafo e retomado, senao o `interrupt`
                    # ficava pendente e a conversa deixava de aceitar mensagens.
                    #
                    # **Antes e nao depois**, e a ordem importa: entre as duas
                    # chamadas um operador pode carregar em «aprovar», e o CAS
                    # decide quem vence. Reencaminhar primeiro alargava essa
                    # janela pelo tempo de uma chamada ao HND.
                    await self._substituir_pendentes(thread_id)
                    await self._reencaminhar(invocacoes)
                    # KAM-221: **depois** do HND, e nao antes do `substituir`,
                    # para nao alargar a janela do KAM-114. Um cliente que escreve
                    # a um humano tambem abriu a janela.
                    await self._cliente_escreveu(base)
                    desfecho = "entregue_ao_hnd"
                else:
                    # KAM-221: antes do grafo, para o valor chegar antes da
                    # resposta do bot.
                    with passo(Passo.AVISOS_RETIDOS):
                        entregues = await self._cliente_escreveu(base)
                    # KAM-380. Os avisos saem no WhatsApp: a pagina do Assistente nao os mostra,
                    # e quem la escreveu ficava a espera de uma resposta. E um «ola» com uma nota
                    # de voz ao lado nao foi so uma saudacao: o que nao se leu pede resposta.
                    tudo_lido = all(
                        i.message_id is not None or i.type in TIPOS_IGNORADOS for i in invocacoes
                    )
                    if canal != CANAL_PAINEL and tudo_lido:
                        marca_dos_avisos = AVISOS_ENTREGUES.set(entregues)
                    with passo(Passo.SEGUNDA_PESSOA):
                        resto, janela, textos = await self._sem_as_da_segunda_pessoa(
                            invocacoes, janela, textos
                        )
                    with passo(Passo.COMPROVATIVOS):
                        resto, janela, textos, anexo = await self._sem_os_comprovativos(
                            resto, janela, textos
                        )
                    com_que_ler = [i for i in resto if not sem_nada_que_ler(i)]
                    por_responder = com_que_ler or [
                        i for i in resto if i.type not in TIPOS_IGNORADOS
                    ]
                    if not resto:
                        desfecho = "executado"
                    elif not por_responder:
                        desfecho = "ignorado"
                    else:
                        # Decide a escrita, depois a que tem o que ler: a imagem que veio com ela
                        # nao pede resposta, e uma nota de voz nao cala o texto que a acompanha.
                        base = next((i for i in por_responder if i.message_id), por_responder[0])
                        estado = estado_inicial(base)
                        if not com_que_ler:
                            estado["input_kind"] = ENTRADA_SEM_TEXTO
                        # KAM-384. A imagem que veio com o texto que decide segue com ele.
                        # shortcut: so a primeira do lote chega ao estado, e as outras ficam
                        # guardadas; revê-se com o primeiro passo que leia mais do que uma.
                        estado["asset_id"] = next(
                            (i.asset_id for i in (base, *resto) if i.asset_id is not None), None
                        )
                        estado["anexo"] = anexo
                        if not com_que_ler and estado["asset_id"] is not None:
                            estado["imagem_em"] = self._hora()
                        # KAM-223. **A janela enche-se aqui, e redigida, antes do
                        # `ainvoke`**: o LangGraph grava a entrada no *checkpoint*
                        # antes do primeiro no, e um PAN cru que entrasse aqui ficava
                        # la mesmo com o `guard_in` a redigi-lo depois (cabecalho de
                        # `guardas/entrada.py`). O texto vem da base pelo
                        # `message_id` (lido acima), e nunca do contrato.
                        if janela:
                            estado["messages"] = janela
                            # KAM-426: um lote coalescido le-se inteiro, e nao so a ultima.
                            estado["mensagens_do_turno"] = tuple(m["id"] for m in janela)
                        try:
                            # A porta do processo e `async` (KAM-186): le o
                            # entitlement, o contacto e o *checkpoint* antes de
                            # devolver o grafo. A sincrona continua a servir.
                            with passo(Passo.ESCOLHER_O_GRAFO):
                                grafo = self._grafos(base)
                                if inspect.isawaitable(grafo):
                                    grafo = await grafo
                        except VerticalRecusadaError:
                            grafo = None
                            desfecho = DESFECHO_SERVICO_INDISPONIVEL
                        config = {"configurable": {"thread_id": thread_id}}
                        if (
                            grafo is not None
                            and not com_que_ler
                            and await self._do_mesmo_album(grafo, config, por_responder)
                        ):
                            grafo = None
                            desfecho = "ignorado"
                        if grafo is not None:
                            janela, por_guardar, moradas = await self._tirar_os_dados(
                                grafo, config, base.turn_id, janela, textos
                            )
                            # KAM-338: as mais antigas saem na propria entrada, para a
                            # gravacao do `__start__` nao passar a janela.
                            if janela:
                                estado["messages"] = [
                                    *await recorte_da_entrada(grafo, config, janela),
                                    *janela,
                                ]
                            marca_dos_dados = TEXTOS_POR_GUARDAR.set(por_guardar)
                            marca_da_morada = MORADAS_POR_GUARDAR.set(moradas)
                            try:
                                fim = await grafo.ainvoke(estado, config)
                            finally:
                                TEXTOS_POR_GUARDAR.reset(marca_dos_dados)
                                MORADAS_POR_GUARDAR.reset(marca_da_morada)
                            if self._ao_acabar is not None:
                                with passo(Passo.ESTADO_DA_VENDA):
                                    await self._ao_acabar(base, fim)
                            desfecho = "executado"
        except BaseException as erro:  # noqa: BLE001 — repassado a quem chama
            METRICAS.contar(METRICA_TURNOS, "falhou")
            METRICAS.medir(METRICA_DURACAO, (self._agora() - comecou) * 1_000)
            acabou(base.turn_id, erro)
            self._falhar(lote, erro)
            if isinstance(erro, asyncio.CancelledError):
                raise
            return
        finally:
            if marca_dos_avisos is not None:
                AVISOS_ENTREGUES.reset(marca_dos_avisos)
            if marca_do_canal is not None:
                CANAL_DO_TURNO.reset(marca_do_canal)
            if marca_do_inicio is not None:
                INICIO_DO_TURNO.reset(marca_do_inicio)

        acabou(base.turn_id)
        METRICAS.contar(METRICA_TURNOS, desfecho)
        METRICAS.medir(METRICA_DURACAO, (self._agora() - comecou) * 1_000)
        resultado = DesfechoDoTurno(
            desfecho=desfecho, turn_id=base.turn_id, coalescidos=len(lote) - 1
        )
        for pendente in lote:
            if not pendente.espera.done():
                pendente.espera.set_result(resultado)

    @staticmethod
    def _falhar(pendentes: list[Pendente], erro: BaseException) -> None:
        """Entrega o erro a quem esperava. Um `Future` por resolver e um pedido
        pendurado, e um pedido pendurado nao da erro nenhum."""
        for pendente in pendentes:
            if not pendente.espera.done():
                pendente.espera.set_exception(erro)
