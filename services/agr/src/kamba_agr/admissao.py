"""A admissao: ritmo, coalescencia, tecto por *tenant* e contrapressao.

Criterios 3 e 5 do KAM-025, e as regras 2, 3 e 4 do `docs/tecnica/02` §15.2.
Isto corre **antes** da tranca, e e o que decide se um turno chega a esperar por
ela. A tranca espera sempre (`trancas.py`); quem desiste e quem recusa e este
modulo.

## A tensao entre o criterio 2 e o criterio 3, escrita porque e real

O criterio 2 pede que «20 mensagens concorrentes da mesma `thread_id`» dem
«20 turnos **em serie** (0 execucoes sobrepostas, ordem de chegada
preservada)». O criterio 3 pede que «mensagens que chegam durante um turno
ficam em fila e sao **coalescidas** se distarem < 1,5 s».

**Vinte mensagens concorrentes distam muito menos de 1,5 s uma da outra.** Com
a coalescencia ligada no valor *proposta*, as vinte do criterio 2 davam **um**
turno, nao vinte — e o criterio 2 ficava impossivel de cumprir a letra.

A leitura que se adopta, e que o proprio criterio 3 autoriza ao dizer
«configuravel»: **a coalescencia e uma janela configuravel, e o criterio 2 e a
propriedade da tranca, medida com a janela a zero.** Os dois provam-se, e nao o
mesmo:

- com `AGR_COALESCENCIA_MS = 0`, vinte mensagens dao vinte turnos em serie e por
  ordem — e o que a tranca garante, sem a coalescencia a mascarar;
- com `AGR_COALESCENCIA_MS = 1500` (a omissao *proposta*), as que distam menos
  de 1,5 s juntam-se num turno, e o `agr_coalesced_total` conta-as.

Sem a janela a zero, um defeito na tranca ficava invisivel: um turno a correr
sozinho passa o teste da serializacao por nao haver segundo turno nenhum. A
tensao fica registada em `docs/dividas-documentais.md` para quem escrever o
criterio da proxima vez; nao se marca uma caixa com a outra leitura.

## O que cada tecto e, e porque e esta a forma

**Ritmo por contacto — 20 msgs/min, *descarte silencioso* (criterio 5).**
Janela deslizante e nao *token bucket*: o criterio conta «msgs/min», e um
*bucket* com a mesma media aceita vinte de rajada e depois nada. O cliente sabe-o
**uma vez por excesso** (KAM-603, `aviso_do_ritmo.py`), e nos sempre: conta em
`agr_admitted_rejected_total{motivo="ritmo"}` e escreve **um** aviso por
contacto por janela — o «aviso unico» do criterio. Um aviso por mensagem
descartada era o atacante a escolher quantas linhas de registo escrevemos.

**O ritmo conta *mensagens*, e nao *entregas* da mesma mensagem.** E uma
correccao da revisao adversarial, e o cenario era este: a re-entrega do mesmo
*job* — que o BullMQ faz, e que o KAM-025 **conta com** — gastava uma quota
nova em cada volta. Com o tecto do *tenant* cheio, vinte 503 do mesmo `wamid`
consumiam os vinte lugares do minuto, e a mensagem **seguinte**, legitima, era
descartada em silencio. Isto e precisamente o que o DoD da idempotencia diz nao
acontecer («re-entrega de *job* sem efeitos duplicados»): o efeito duplicado
existia, e era o descarte de outra mensagem.

Fecha-se por duas vias, e as duas sao precisas:

1. o `turn_id` ja contado na janela nao conta outra vez (`_contados`);
2. o ritmo verifica-se **depois** da vaga do *tenant* (`api_interna.py`), para
   que uma recusa por tecto nao gaste quota nenhuma.

**E os tres dicionarios encolhem.** O `_em_curso` ja apagava a chave a zero; o
`_chegadas` e o `_avisado` **nao**, e cresciam com um `thread_id` por contacto
para sempre — a mesma classe de defeito que este modulo nomeia, a passar ao lado
no mesmo ficheiro que a nomeia. A limpeza faz-se na propria passagem da janela,
que e quando ja se esta a olhar para a chave; um varrimento periodico era um
temporizador a mais para a mesma coisa.

**Ritmo do dono — 60 msgs/hora, *proposta* (KAM-118).** Pelo **mesmo**
mecanismo, e nao por um caminho ao lado: a mesma janela deslizante por
`thread_id`, a mesma desduplicacao por `turn_id`, o mesmo descarte silencioso
com o mesmo motivo (`ritmo`, dicionario §3.30). O que muda e que um turno com
`persona: dono` passa por **duas** janelas e nao uma — a do minuto, que todos
pagam, e a da hora, que e so do dono. Sao duas e nao uma trocada, porque o
tecto do dono nao e um alivio do do cliente: sessenta numa hora com vinte num
minuto e o que o criterio 10 do KAM-118 pede, e trocar a janela deixava o dono
escrever sessenta mensagens no mesmo minuto. A memoria por contacto passa a
guardar a hora inteira so para os contactos que sao dono — um por *tenant*.

**Tecto de concorrencia por *tenant* — conversas ao mesmo tempo (criterio 5).** E o
anti-vizinho-ruidoso da regra 2 do §15.2. **Conta conversas e nao mensagens**
(KAM-625): as mensagens de um cliente esperam umas pelas outras na tranca dele,
e por isso correm um turno de cada vez; a contar mensagens, um so cliente com
quatro seguidas enchia a loja e deixava os outros de fora. **E por processo**, e isso fica dito: com N replicas do
AGR o tecto efectivo e 6xN. Um tecto verdadeiramente distribuido pede um
contador em Redis, que e um ticket que ninguem abriu; o que este tecto compra, e
que a *suite* mede, e que um *tenant* com mil mensagens em fila nao esgota os
*workers* do processo. A calibracao e do KAM-084.

**Contrapressao (regra 4 do §15.2).** Passado o limiar, conta-se em
`agr_backpressure_total`. **Nao se activa o modo deterministico**, que e o
KAM-037 e nao existe: o que aqui nasce e o sinal que ele vai consumir. Dizer
«activa» era afirmar um comportamento que nenhum codigo tem.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import os
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Final

from .contexto import PERSONA_DONO, InvocacaoDoAgente
from .metricas import (
    METRICA_COALESCIDAS,
    METRICA_CONTRAPRESSAO,
    METRICA_FILA,
    METRICA_RECUSADOS,
    METRICAS,
)

#: Mensagens por minuto e por contacto. *Proposta* — o criterio 5 escreve-a
#: como omissao proposta, e calibra-se em KAM-084.
RITMO_POR_CONTACTO: Final = 20
#: A janela do ritmo, em segundos. Um minuto, que e a unidade do criterio.
JANELA_DO_RITMO_S: Final = 60.0

#: Mensagens por hora do dono (persona `dono`). *Proposta* — o criterio 10 do
#: KAM-118 escreve «limite de 60 mensagens/hora do dono (*proposta*)», e o
#: bloco manda os limiares ser configuraveis.
RITMO_DO_DONO_POR_HORA: Final = 60
#: A janela do tecto do dono, em segundos. Uma hora, a unidade do criterio.
JANELA_DO_DONO_S: Final = 3_600.0
#: Conversas em curso por *tenant*, neste processo. *Proposta* (criterio 5). Eram 3 ate ao KAM-625: no ensaio
#: de `docs/evidencia/KAM-625.md`, com seis clientes a mandar quatro mensagens cada, o ultimo passou de 9,7 para 3,1 s; acima
#: de 6 quase nao mudou.
TECTO_POR_TENANT: Final = 6
#: Mensagens em maos de uma conversa que ja tem vaga. *Proposta* (KAM-625): eram tres na loja toda. Cada uma prende um
#: lugar do *shim* enquanto espera pelas anteriores, e com mais do que isto as ultimas passavam dos 30 s que ele espera:
#: um album de dez fotografias, que correm uma a uma, repetia turnos. A que fica de fora volta dai a um segundo.
MENSAGENS_POR_CONVERSA: Final = 3
#: Distancia maxima entre duas mensagens para se juntarem. *Proposta*
#: (criterio 3): 1,5 s.
COALESCENCIA_MS: Final = 1_500
#: Turnos a espera a partir dos quais se conta contrapressao. *Proposta*; e o
#: «limiar» da regra 4 do §15.2, que nenhum documento numera.
LIMIAR_DE_CONTRAPRESSAO: Final = 100
#: Vagas que um evento **prioritario** tem **acima** do tecto do *tenant*.
#: *Proposta* (KAM-038, criterio 8; dicionario §3.33).
#:
#: E a outra metade da regra 2 do §15.2 — «tecto de concorrencia por tenant
#: (anti vizinho ruidoso) **e prioridade de eventos de pagamento sobre
#: conversa**» —, e a primeira metade ja estava.
#:
#: **Acima e nao dentro**, e a escolha tem consequencia medida: descontar a
#: reserva do tecto baixava a concorrencia de conversa de 3 para 2 e mudava o
#: criterio 5 do KAM-025, que foi medido com 3. O anti-vizinho-ruidoso sobrevive
#: porque o lugar extra so serve eventos `payment.*`, cujo ritmo e do
#: facilitador e nao do cliente — um *tenant* nao o pode encher escrevendo
#: mensagens. Calibra-se em KAM-084, com os outros quatro.
RESERVA_DE_PAGAMENTO: Final = 1

#: As variaveis que mexem nos quatro numeros acima. Dicionario §3.24.
VAR_RITMO: Final = "AGR_RITMO_POR_CONTACTO"
VAR_TECTO: Final = "AGR_TECTO_POR_TENANT"
VAR_COALESCENCIA: Final = "AGR_COALESCENCIA_MS"
VAR_LIMIAR: Final = "AGR_LIMIAR_DE_CONTRAPRESSAO"
VAR_RESERVA: Final = "AGR_RESERVA_DE_PAGAMENTO"
#: KAM-118. O tecto do dono. Nome a fixar no dicionario §3.24 pelo mesmo ticket.
VAR_RITMO_DO_DONO: Final = "AGR_RITMO_DO_DONO_POR_HORA"


class RitmoExcedidoError(RuntimeError):
    """O contacto passou o limite de mensagens por minuto. Descarte silencioso."""


class TectoDoTenantCheioError(RuntimeError):
    """O tecto de concorrencia do *tenant* esta cheio. O chamador recebe 503."""


def _inteiro(variavel: str, omissao: int, ambiente: dict[str, str] | None = None) -> int:
    """Le um inteiro >= 0 do ambiente, ou a omissao.

    Um valor que nao e inteiro **levanta** em vez de cair na omissao, pela
    razao do `port()` do `kamba_core`: um tecto mal escrito que caia em silencio
    na omissao e um tecto que ninguem configurou a parecer configurado. A
    mensagem nao repete o valor — ele vem do ambiente e pode ser qualquer coisa.
    """
    cru = (ambiente if ambiente is not None else os.environ).get(variavel)
    if cru is None or cru.strip() == "":
        return omissao
    try:
        valor = int(cru.strip())
    except ValueError:
        raise ValueError(f"{variavel} nao e um inteiro") from None
    if valor < 0:
        raise ValueError(f"{variavel} e negativo")
    return valor


@dataclass(frozen=True, slots=True)
class Tectos:
    """Os seis numeros, lidos uma vez no arranque."""

    ritmo_por_contacto: int = RITMO_POR_CONTACTO
    tecto_por_tenant: int = TECTO_POR_TENANT
    coalescencia_ms: int = COALESCENCIA_MS
    limiar_de_contrapressao: int = LIMIAR_DE_CONTRAPRESSAO
    reserva_de_pagamento: int = RESERVA_DE_PAGAMENTO
    #: KAM-118. Zero e **sem tecto**, como o `ritmo_por_contacto`.
    ritmo_do_dono_por_hora: int = RITMO_DO_DONO_POR_HORA

    @classmethod
    def do_ambiente(cls, ambiente: dict[str, str] | None = None) -> Tectos:
        return cls(
            ritmo_por_contacto=_inteiro(VAR_RITMO, RITMO_POR_CONTACTO, ambiente),
            tecto_por_tenant=_inteiro(VAR_TECTO, TECTO_POR_TENANT, ambiente),
            coalescencia_ms=_inteiro(VAR_COALESCENCIA, COALESCENCIA_MS, ambiente),
            limiar_de_contrapressao=_inteiro(
                VAR_LIMIAR, LIMIAR_DE_CONTRAPRESSAO, ambiente
            ),
            reserva_de_pagamento=_inteiro(VAR_RESERVA, RESERVA_DE_PAGAMENTO, ambiente),
            ritmo_do_dono_por_hora=_inteiro(
                VAR_RITMO_DO_DONO, RITMO_DO_DONO_POR_HORA, ambiente
            ),
        )


@dataclass(slots=True)
class Pendente:
    """Uma invocacao a espera de entrar num turno, com a hora a que chegou.

    O `espera` e um `Future` do *loop* a correr, e nao um `asyncio.Future()` a
    seco: o construtor sem argumentos vai ao `get_event_loop()`, que em Python
    3.12 ja avisa e em 3.14 levanta fora de uma corrotina. Criar pelo *loop*
    corrente diz, no sitio, de quem e o `Future`.
    """

    invocacao: InvocacaoDoAgente
    chegou_em: float
    espera: asyncio.Future = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )


def _e_toque(pendente: Pendente) -> bool:
    """O pendente e um toque num botao: a invocacao traz `botao` (KAM-211)."""
    return getattr(pendente.invocacao, "botao", None) is not None


def _corre_sozinho(pendente: Pendente) -> bool:
    """O pendente nao coalesce: um toque (KAM-211) ou uma foto do dono (KAM-231).

    O estado do turno sai da **primeira** invocacao do lote, e o `asset_id`,
    como o `botao`, e dela. Dez fotos de um album chegam a menos de 1,5 s umas
    das outras: coalescidas, davam **um** rascunho e perdiam nove fotos sem
    erro, e uma foto atras de um texto perdia-se do mesmo modo. Achado da
    revisao adversarial do KAM-231, medido no executor. A imagem de um cliente (KAM-384)
    junta-se ao texto que veio com ela, e o `turno.py` leva a referencia dela.
    """
    invocacao = pendente.invocacao
    return _e_toque(pendente) or (
        getattr(invocacao, "asset_id", None) is not None and invocacao.persona == PERSONA_DONO
    )


class Admissao:
    """Ritmo, coalescencia, tecto por *tenant* e contrapressao, num objecto.

    `relogio` e injectado para que a janela do ritmo e a da coalescencia se
    testem com um relogio fixo em vez de com `sleep` — a mesma escolha que o
    `tests_eventos_consumo` fez com a escada de recuo, e pela mesma razao: o
    teste mede a regra, nao a paciencia de quem o corre.
    """

    def __init__(
        self,
        tectos: Tectos | None = None,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tectos = tectos or Tectos()
        self._agora = relogio
        self._chegadas: dict[str, collections.deque[float]] = {}
        #: Os `turn_id` ja contados, por `thread_id`, com o instante em que o
        #: foram. E o que impede a re-entrega do mesmo *job* de gastar quota
        #: nova — ver a *docstring* do modulo.
        self._contados: dict[str, dict[str, float]] = {}
        self._avisado: dict[str, float] = {}
        #: KAM-603. O ultimo descarte de cada conversa, para saber se este e o mesmo excesso.
        self._excedido: dict[str, float] = {}
        self._em_curso: dict[str, dict[object, int]] = {}
        self._a_espera = 0

    # ---------------------------------------------------------------- ritmo

    def aceita_o_ritmo(self, invocacao: InvocacaoDoAgente) -> bool:
        """`True` se o contacto ainda tem quota na janela. Criterio 5.

        A chave e `thread_id`, que **ja e** `(tenant_id, contact_id)`: um
        contacto do *tenant* A e outro do B nunca partilham quota, e o mesmo
        contacto em dois canais do mesmo *tenant* partilha-a — que e o que «por
        contacto» quer dizer.
        """
        janelas = self._janelas_de(invocacao)
        if not janelas:
            return True
        agora = self._agora()
        chave = invocacao.thread_id
        # A memoria guarda a janela **mais longa** deste contacto: e a unica
        # forma de a da hora contar o que a do minuto ja esqueceu.
        limite = agora - max(janela for janela, _ in janelas)
        chegadas = self._chegadas.get(chave) or collections.deque()
        while chegadas and chegadas[0] <= limite:
            chegadas.popleft()
        contados = {
            turn_id: visto
            for turn_id, visto in (self._contados.get(chave) or {}).items()
            if visto > limite
        }
        # A re-entrega do mesmo *job* nao gasta quota nova: ja a gastou.
        if invocacao.turn_id in contados:
            self._guardar_ritmo(chave, chegadas, contados)
            return True
        for janela, tecto in janelas:
            dentro = sum(1 for chegada in chegadas if chegada > agora - janela)
            if dentro >= tecto:
                METRICAS.contar(METRICA_RECUSADOS, "ritmo")
                self._guardar_ritmo(chave, chegadas, contados)
                return False
        chegadas.append(agora)
        contados[invocacao.turn_id] = agora
        self._guardar_ritmo(chave, chegadas, contados)
        return True

    def _janelas_de(self, invocacao: InvocacaoDoAgente) -> list[tuple[float, int]]:
        """As janelas `(segundos, tecto)` que este turno paga. Zero e sem tecto.

        **A persona le-se da invocacao, que e o veredicto do CHR** contra
        `contacts.papel` — nunca do texto. Um cliente que escreva «sou o dono»
        continua a ser `cliente` aqui, e paga so a janela do minuto.
        """
        janelas: list[tuple[float, int]] = []
        if self._tectos.ritmo_por_contacto:
            janelas.append((JANELA_DO_RITMO_S, self._tectos.ritmo_por_contacto))
        if invocacao.persona == PERSONA_DONO and self._tectos.ritmo_do_dono_por_hora:
            janelas.append((JANELA_DO_DONO_S, self._tectos.ritmo_do_dono_por_hora))
        return janelas

    def _guardar_ritmo(self, chave: str, chegadas, contados: dict[str, float]) -> None:
        """Guarda o estado da janela, **ou apaga a chave quando esvazia**.

        Sem o apagar, o dicionario cresce com um `thread_id` por contacto e
        nunca encolhe: memoria ilimitada a custa de outrem, a razao do
        `MAXIMO_DE_CANAIS` do `chr/contrato.ts`. Era o unico dos tres que nao
        o fazia, e passou ao lado no mesmo ficheiro que o nomeia — achado da
        revisao adversarial.
        """
        if chegadas:
            self._chegadas[chave] = chegadas
        else:
            self._chegadas.pop(chave, None)
        if contados:
            self._contados[chave] = contados
        else:
            self._contados.pop(chave, None)

    def deve_avisar(self, invocacao: InvocacaoDoAgente) -> bool:
        """`True` uma vez por contacto por janela. O «aviso unico» do criterio 5.

        Aproveita a passagem para apagar as entradas expiradas: o dicionario
        tambem crescia com um `thread_id` por contacto para sempre. Varre-se
        aqui e nao num temporizador porque este caminho so corre quando ha
        descarte, que e raro — e um varrimento sobre um dicionario de milhares
        de chaves, nesse ritmo, nao e um custo.
        """
        agora = self._agora()
        limite = agora - JANELA_DO_RITMO_S
        ultimo = self._avisado.get(invocacao.thread_id)
        for chave in [c for c, visto in self._avisado.items() if visto <= limite]:
            del self._avisado[chave]
        if ultimo is not None and ultimo > limite:
            return False
        self._avisado[invocacao.thread_id] = agora
        return True

    def novo_excesso(self, invocacao: InvocacaoDoAgente) -> bool:
        """`True` no primeiro descarte de cada vez que o contacto passa do limite (KAM-603).

        Por **conversa**, e nao por contacto: quem escreve a dois canais da loja le o aviso em cada um.

        O excesso acaba quando passa uma janela inteira sem descartes. Contar da primeira vez, como o
        `deve_avisar`, dava um aviso por minuto a quem nunca parasse de escrever.
        A memoria e deste processo, como a do ritmo: o que as replicas combinam esta no `aviso_do_ritmo.py`.
        """
        agora = self._agora()
        limite = agora - JANELA_DO_RITMO_S
        for chave in [c for c, visto in self._excedido.items() if visto <= limite]:
            del self._excedido[chave]
        novo = invocacao.conversation_id not in self._excedido
        self._excedido[invocacao.conversation_id] = agora
        return novo

    def esquecer_o_excesso(self, invocacao: InvocacaoDoAgente) -> None:
        """O aviso falhou: a proxima mensagem descartada tenta outra vez."""
        self._excedido.pop(invocacao.conversation_id, None)

    # ------------------------------------------------------- tecto e fila

    @contextlib.asynccontextmanager
    async def vaga(self, invocacao: InvocacaoDoAgente) -> AsyncIterator[None]:
        """Uma vaga no tecto do *tenant*, ou `TectoDoTenantCheioError`.

        **Nao espera.** O criterio 5 quer que um *tenant* com mil mensagens em
        fila nao mexa no p95 de outro, e uma espera dentro do pedido punha as
        mil a ocupar *workers* a dormir. Recusar devolve o *job* a fila com
        atraso, que e contrapressao a funcionar.
        """
        conversa = (invocacao.thread_id, invocacao.conversation_id)
        async with self.vaga_de(invocacao.tenant_id, conversa=conversa):
            yield

    @contextlib.asynccontextmanager
    async def vaga_de(
        self,
        tenant_id: str,
        *,
        prioritario: bool = False,
        conversa: tuple[str, str] | None = None,
    ) -> AsyncIterator[None]:
        """A mesma vaga, por `tenant_id` e com a prioridade do criterio 8.

        Existe porque um evento **nao tem `InvocacaoDoAgente`**: o corpo de
        `/internal/event` e um envelope, e o `tenant_id` dele sai do envelope
        validado. Separar as duas assinaturas foi o que permitiu nao alargar o
        contrato de `vaga`, que e o caminho do turno de conversa e esta medido.

        **`prioritario` da `reserva_de_pagamento` vagas ACIMA do tecto**, e nao
        dentro dele: ver a constante. O efeito e o que o criterio 8 quer — um
        `payment.*` nao espera atras de mensagens de conversa do mesmo *tenant*,
        e o p99 de *lag* dele nao herda a fila delas.

        **`conversa` e a chave do dreno do `turno.py`** (KAM-625): as mensagens
        com a mesma partilham a vaga. Sem ela — um evento — cada entrega conta.
        Uma conversa nova olha so para o tecto de conversas, e nunca para as
        mensagens dos outros: um cliente que escreve muito nao a deixa de fora.
        """
        if self._tectos.tecto_por_tenant == 0:
            # Zero e **sem tecto**, como no ritmo. E o modo em que o criterio 2
            # se mede: vinte mensagens concorrentes da mesma `thread_id` com o
            # tecto a 3 davam dezessete recusas e tres turnos, nao vinte turnos
            # em serie. O criterio 5 mede o tecto em bateria propria. E a mesma
            # leitura que a janela da coalescencia: o que o criterio 2 prova e a
            # tranca, e os tectos desligam-se para a deixar ver.
            yield
            return
        tecto = self._tectos.tecto_por_tenant
        if prioritario:
            tecto += self._tectos.reserva_de_pagamento
        chave: object = object() if conversa is None else conversa
        vagas = self._em_curso.get(tenant_id, {})
        if chave in vagas:
            cheio = vagas[chave] >= MENSAGENS_POR_CONVERSA
        else:
            cheio = len(vagas) >= tecto
        if cheio:
            METRICAS.contar(METRICA_RECUSADOS, "tecto_do_tenant")
            raise TectoDoTenantCheioError("tecto_do_tenant")
        vagas = self._em_curso.setdefault(tenant_id, vagas)
        vagas[chave] = vagas.get(chave, 0) + 1
        try:
            yield
        finally:
            vagas[chave] -= 1
            if not vagas[chave]:
                del vagas[chave]
            if not vagas:
                # Sem isto, o dicionario cresce com um *tenant* por chave e
                # nunca encolhe — memoria ilimitada a custa de outrem, a razao
                # do `MAXIMO_DE_CANAIS` do `chr/contrato.ts`.
                del self._em_curso[tenant_id]

    @contextlib.contextmanager
    def na_fila(self):
        """Conta um turno a espera, e a contrapressao quando passa o limiar."""
        self._a_espera += 1
        METRICAS.medir(METRICA_FILA, self._a_espera)
        if self._a_espera == self._tectos.limiar_de_contrapressao:
            # No igual e nao no maior, para contar a **passagem** do limiar e
            # nao cada turno acima dele: um contador que soma a cada turno sob
            # carga mede a carga, nao as vezes que a fila transbordou.
            METRICAS.contar(METRICA_CONTRAPRESSAO)
        try:
            yield
        finally:
            self._a_espera -= 1
            METRICAS.medir(METRICA_FILA, self._a_espera)

    @property
    def a_espera(self) -> int:
        return self._a_espera

    @property
    def tectos(self) -> Tectos:
        """Os cinco numeros com que esta admissao arrancou.

        **Publico porque o criterio 8 do KAM-037 precisa de dois deles.** A
        contrapressao que move um *tenant* para o modo deterministico e «no
        tecto de concorrencia **e** com a fila acima do limiar», e os dois
        limiares vivem aqui — le-los do ambiente outra vez no detector dava-lhe
        um `Tectos` que podia nao ser **este**, porque quem constroi a
        `Admissao` pode passar-lhe um proprio (e a bateria passa).

        Devolve o `dataclass` `frozen`, pelo que quem le nao pode mexer.
        """
        return self._tectos

    def em_curso(self, tenant_id: str) -> int:
        """Quantas conversas (e entregas de eventos) do *tenant* correm agora."""
        return len(self._em_curso.get(tenant_id, {}))

    @property
    def chaves_guardadas(self) -> tuple[int, int, int]:
        """`(chegadas, avisados, em_curso)`. Para os testes de crescimento."""
        return (len(self._chegadas), len(self._avisado), len(self._em_curso))

    # ------------------------------------------------------- coalescencia

    def coalescer(
        self, pendentes: list[Pendente]
    ) -> tuple[list[Pendente], list[Pendente]]:
        """Parte os pendentes no lote que corre agora e no que fica.

        Entra o primeiro; entram os seguintes enquanto distarem menos do que a
        janela **do anterior admitido**, e nao do primeiro. A diferenca
        importa: com a distancia ao primeiro, uma rajada de dez mensagens a
        1,4 s de intervalo dava dois lotes; com a distancia ao anterior da um,
        que e o que «distarem < 1,5 s» diz — a frase fala de duas mensagens
        consecutivas.

        Com a janela a zero, nada coalesce: cada mensagem e um turno. E o modo
        em que o criterio 2 se mede (ver a *docstring* do modulo).
        """
        if not pendentes:
            return [], []
        janela = self._tectos.coalescencia_ms / 1_000.0
        if janela <= 0:
            return pendentes[:1], pendentes[1:]
        lote = [pendentes[0]]
        # **Um toque num botao nao coalesce** (KAM-211). O estado do turno sai da
        # `primeira` invocacao do lote, e o `botao` e dela: um toque que entrasse
        # num lote atras de um texto perdia-se sem o `confirmar` ser chamado, e
        # um texto atras de um toque corria como se fosse o toque. Por isso um
        # toque corre sozinho, e fecha o lote de quem vem antes.
        if _corre_sozinho(pendentes[0]):
            return lote, pendentes[1:]
        for pendente in pendentes[1:]:
            if _corre_sozinho(pendente) or pendente.chegou_em - lote[-1].chegou_em >= janela:
                break
            lote.append(pendente)
        if len(lote) > 1:
            METRICAS.contar(METRICA_COALESCIDAS, quanto=len(lote) - 1)
        return lote, pendentes[len(lote) :]
