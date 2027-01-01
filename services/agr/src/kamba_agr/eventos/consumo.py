"""A entrega de um evento ao AGR, do corpo ao efeito (KAM-038).

E a decisao toda, e testa-se sem fila nenhuma — a casca do BullMQ fica em
TypeScript, pelo molde do `agr/shim.ts` (ADR-L004, Decisao 1). O que corre aqui
e, por ordem:

    ler o corpo da entrega          (quatro campos, forma fechada)
    ler o envelope                  -> invalido: DLQ sem envelope, e acabou
    confrontar os ponteiros da fila -> divergem: DLQ sem envelope, e acabou
    rotear por `(tipo, versao)`     -> sem rota: DLQ com alerta (criterio 3)
    validar o payload               -> fora do contrato: DLQ sem envelope
    filtrar por entitlement         -> nenhum: `sem_entitlement`, sem DLQ
    por consumidor:
      resolver o contacto           (fora da tranca)
      async with tranca(thread_id): (criterio 5)
        ler quem tem a palavra
        consumir(..., efeito)       (KAM-006: marca + efeito, uma transaccao)

## O efeito corre **dentro** da transaccao, e a razao e o criterio 2

O §6.3 escreve «aplicar efeitos na BD (mesma transaccao); COMMIT; efeitos
externos: tabela de accoes com `Idempotency-Key`». A notificacao e um efeito
externo — mas o Outbound e uma **fila** e nao uma chamada a Meta (quem fala com
a Meta e o trabalhador dele), pelo que enfileirar e curto e cabe na transaccao.
Poe-se la de proposito, e o que isso compra e simetrico:

* se a notificacao falhar, o `ROLLBACK` leva a marca com ela e a re-entrega
  volta a tentar — **nao ha marca sem efeito**. E «falhar» inclui o
  `sem_template`, que **levanta** (`NotificacaoNaoEntregue`): a primeira versao
  contava-o e seguia, e deixava uma linha em `events_consumed` sem mensagem
  nenhuma — no dia em que o KAM-024 aprovasse os *templates*, a re-entrega dava
  `duplicado` e o cliente nunca era avisado. Achado da revisao adversarial, e era
  o unico caminho que hoje corre;
* se o `COMMIT` falhar depois de a notificacao passar, a re-entrega repete a
  notificacao com a **mesma** chave `consumer:event_id:accao`, e a
  `UNIQUE (tenant_id, idempotency_key)` de `outbound_messages` nao enfileira
  nada — **nao ha efeito duplicado**.

A alternativa — efeito depois do `COMMIT` — deixava a primeira janela aberta: um
processo que morresse ali marcava o evento como consumido e ninguem era
notificado. E a janela que a `evt_acoes` do §6.3 existe para fechar, e ela
continua **sem escritor** (credor: KAM-006). Fechamo-la por desenho em vez de
por tabela.

## A prioridade dos eventos de pagamento

O criterio 8 e a regra 2 do §15.2. Ela nao se faz aqui: faz-se na **admissao**,
que e quem tem o tecto por *tenant* — um evento `payment.*` entra com a reserva
`AGR_RESERVA_DE_PAGAMENTO` **acima** do tecto, e nao dentro dele. O que este
modulo da e o `prioritario` do `Consumidor`, derivado do prefixo do tipo, e o
*lag* medido por consumidor para que o p99 do criterio seja mensuravel.

## O que este modulo nao faz

**Nao conta tentativas.** O `tentativas` vem do corpo, que o traz do
`attemptsMade` do *job*: com duas replicas do consumidor, um contador nosso
contava metade cada uma e o evento ia para a DLQ ao dobro das tentativas — ou
nunca ia. E a mesma razao que o `trabalhador_bullmq.ts` do KAM-006 escreve.

**Nao registra conteudo.** Nem `payload`, nem `event_id`, nem `tenant_id`: o que
vai a registo e o desfecho e o motivo, que sao constantes deste codigo e de
lista fechada.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, NoReturn, Protocol

from kamba_core import tenant_guard
from kamba_core.eventos import (
    ADIAMENTO_POR_OMISSAO,
    TENTATIVAS,
    Adiar,
    OpcoesDoConsumo,
    Resultado,
    atraso_da_tentativa_do_consumidor,
    consumir,
)
from kamba_core.eventos.entrega import SQL_ENVELOPE_DO_ARQUIVO
from kamba_core.eventos.falha import (
    ENVELOPE_EM_FALTA,
    PRECONDICAO_POR_CUMPRIR,
    codigo_da_falha,
)
from kamba_core.eventos.contratos import (
    PayloadInvalidoError,
    TipoDesconhecidoError,
    VersaoDesconhecidaError,
    validar_payload,
)
from kamba_core.id_estavel import id_estavel

from ..encomenda_incerta import IncertaPorLer
from ..handoff.portas import ConversaPausadaPelaPlataforma, HandoffIndisponivel
from ..handoff.servico import ServicoDeHandoff
from ..metricas import METRICA_EVT_CONSUMIDOS, METRICA_EVT_LAG, MetricasDoAgr
from ..tls.preparacao import Passagem
from . import guardados, handlers, incertas
from .desfechos import (
    DESFECHOS_DO_EVENTO,
    MOTIVO_ENVELOPE_INVALIDO,
    MOTIVO_SEM_TEMPLATE,
    MOTIVO_TIPO_DESCONHECIDO,
    MOTIVO_VERSAO_DESCONHECIDA,
)
from .dlq import TENTATIVAS_ESGOTADAS, FilaDeMortos
from .encomenda import EncomendaPorLigar, LeituraDaEncomenda, PortaDaEncomenda
from .envelope import Envelope, EnvelopeInvalidoError, ler_envelope
from .espera import Espera, espera_de
from .notificacao import NotificacaoNaoEntregue, Notificador
from .subscricoes import Consumidor, por_tipo_e_versao, versoes_subscritas
from .turnos import LeitorDeConversas, thread_do_evento

#: Os quatro campos do corpo de `/internal/event` (dicionario §3.33). Lista
#: **fechada**: um campo a mais e um corpo que nao conhecemos, e recusa-se.
#:
#: **O `event_id` e o `tenant_id` sao ponteiros da fila e nao autoridade.** A
#: unica coisa que fazem e permitir abrir uma entrada na DLQ quando o envelope
#: **nao se le** — sem eles, esse evento desaparecia em silencio, porque as
#: colunas `event_id` e `tenant_id` da `events_dlq` sao `NOT NULL`. Quando o
#: envelope se le, confrontam-se com ele e uma divergencia recusa a entrega: o
#: contexto de *tenant* do consumo sai **sempre** do envelope validado
#: (criterio 4, ADR-015).
CAMPOS_DA_ENTREGA: Final = ("event_id", "tenant_id", "envelope", "tentativas")

#: Os desfechos que merecem linha de registo. O caminho feliz **nao** escreve
#: nada: uma linha por evento consumido enchia o registo com o que ja esta na
#: metrica, e a *allowlist* de `docs/tecnica/08` §7.3 nao tem onde levar o que
#: distinguiria uma linha da outra.
DESFECHOS_QUE_AVISAM: Final = ("para_dlq", "adiado", "sem_entitlement")


class EntregaInvalidaError(ValueError):
    """O corpo nao e uma entrega de evento. O chamador leva 400.

    O `codigo` tem forma de identificador e **nunca** leva o valor recusado,
    pela razao do `InvocacaoInvalidaError` do KAM-025: um corpo invalido pode
    ser qualquer coisa.
    """

    def __init__(self, codigo: str) -> None:
        super().__init__(codigo)
        self.codigo = codigo


@dataclass(frozen=True, slots=True)
class Entrega:
    """O corpo lido: os dois ponteiros da fila, o envelope cru e a tentativa."""

    event_id: str
    tenant_id: str
    envelope: Any
    tentativas: int
    #: KAM-492: desde quando este evento espera por uma resposta, como a ponte o devolveu. Vem no
    #: cabecalho, e nao no corpo. So se le pelo `espera_de`, que recusa um valor absurdo.
    espera_desde: str | None = None


def ler_entrega(corpo: Any, *, espera_desde: str | None = None) -> Entrega:
    """Le o corpo de `/internal/event`. Levanta `EntregaInvalidaError`.

    Recusa — e nao corrige — por esta ordem: o que nao e objecto, campos a mais,
    campos a menos, e campos com a forma errada. **Campos a mais recusam-se**
    pela razao do `ler_invocacao` do KAM-025: o contrato e fechado, e correr com
    metade de um contrato novo e pior do que recusar e deixar a fila repetir.

    O `tentativas` conta a partir de **1**: e o numero da tentativa em curso, e
    um zero aqui era uma entrega que nunca aconteceu.
    """
    if not isinstance(corpo, dict):
        raise EntregaInvalidaError("corpo_nao_e_objecto")
    chaves = set(corpo)
    if chaves - set(CAMPOS_DA_ENTREGA):
        raise EntregaInvalidaError("campo_desconhecido")
    if set(CAMPOS_DA_ENTREGA) - chaves:
        raise EntregaInvalidaError("campo_em_falta")
    for campo in ("event_id", "tenant_id"):
        valor = corpo[campo]
        if not isinstance(valor, str) or not valor:
            raise EntregaInvalidaError(f"campo_invalido_{campo}")
    tentativas = corpo["tentativas"]
    if isinstance(tentativas, bool) or not isinstance(tentativas, int) or tentativas < 1:
        raise EntregaInvalidaError("campo_invalido_tentativas")
    return Entrega(
        event_id=corpo["event_id"],
        tenant_id=corpo["tenant_id"],
        envelope=corpo["envelope"],
        tentativas=tentativas,
        espera_desde=espera_desde,
    )


@dataclass(frozen=True, slots=True)
class DesfechoDaEntrega:
    """O desfecho agregado e o de cada consumidor.

    `atraso_ms` vem preenchido so quando ha retentativa a pedir: e o `delay` que
    quem re-enfileira usa, e vem do `Adiar.atraso_ms` ou da escada do §6.4.
    Nunca se multiplica nada em quem chama — a licao do `× 1000` esquecido que o
    `consumo.py` do KAM-006 escreve.
    """

    desfecho: str
    por_consumidor: tuple[tuple[str, str], ...] = ()
    atraso_ms: int | None = None


class EntregaPorRepetir(RuntimeError):
    """A entrega nao concluiu e **tem** de voltar. O chamador devolve 503.

    Nao e um desfecho: um desfecho diz o que aconteceu ao evento, e aqui nada
    aconteceu. Leva o `atraso_ms` para que quem re-enfileira nao tenha de o
    calcular — e o `desfecho` que o painel conta (`adiado`) ja foi contado antes
    de ela subir.
    """

    def __init__(self, atraso_ms: int, codigo: str, espera_desde: str | None = None) -> None:
        super().__init__(codigo)
        self.atraso_ms = atraso_ms
        self.codigo = codigo
        #: KAM-492: preenchido, isto e uma espera e nao uma falha, e nao conta como tentativa.
        self.espera_desde = espera_desde


class _EsperarPelaResposta(Exception):
    """A espera do KAM-492, levantada **dentro** do consumo: o `ROLLBACK` leva a marca."""

    def __init__(self, espera: Espera) -> None:
        super().__init__("resposta anterior por entregar")
        self.espera = espera


class _Entitlement(Protocol):
    """A fatia de `kamba_core.ten.Entitlement` de que o roteamento depende.

    A mesma do `AgentRegistry` do KAM-027, e de proposito: quem decide se um
    *tenant* tem uma vertical activa e a mesma leitura nos dois caminhos — o
    turno de conversa e o turno por evento —, e duas leituras diferentes davam
    uma vertical activa num e inactiva no outro.
    """

    permitido: bool


class LigacaoDoConsumo:
    """Adapta uma ligacao DB-API ao `ClienteSql` do KAM-006.

    O `consumir` manda `BEGIN`, `COMMIT` e `ROLLBACK` como instrucoes, porque do
    lado TypeScript o cliente e um `pg` em bruto. O `pg8000` em modo
    transaccional **abre a transaccao sozinho** na primeira instrucao, e um
    `BEGIN` explicito dentro de uma transaccao aberta e um aviso do servidor e
    mais nada — o `COMMIT` seguinte fechava a transaccao de fora. Por isso as
    tres traduzem-se na API do condutor em vez de passarem.

    **E uma palavra desconhecida de controlo de transaccao levanta**, em vez de
    passar: se o KAM-006 vier a mandar um `SAVEPOINT` ou um `START TRANSACTION`,
    um adaptador que o deixasse passar punha a marca e o efeito em transaccoes
    diferentes **sem dar erro** — os dois modos de falha que o
    `consumo.py` daquele ticket nomeia por extenso.
    """

    #: As tres que se traduzem.
    TRADUZIDAS: Final = ("BEGIN", "COMMIT", "ROLLBACK")
    #: As que, se aparecerem, significam que o contrato mudou.
    PROIBIDAS: Final = ("START", "END", "SAVEPOINT", "RELEASE", "ABORT")

    __slots__ = ("_ligacao",)

    def __init__(self, ligacao: Any) -> None:
        self._ligacao = ligacao

    def cursor(self) -> Any:
        """Um cursor na mesma transaccao, para quem escreve pela API do condutor (KAM-434)."""
        return self._ligacao.cursor()

    def executar(self, sql: str, parametros: tuple[object, ...] = ()) -> Resultado:
        primeira = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else ""
        if primeira in self.TRADUZIDAS:
            if primeira == "COMMIT":
                self._ligacao.commit()
            elif primeira == "ROLLBACK":
                self._ligacao.rollback()
            # O `BEGIN` nao faz nada: o condutor abre a transaccao na instrucao
            # seguinte, que e precisamente o `set_config` do contexto.
            return Resultado()
        if primeira in self.PROIBIDAS:
            raise RuntimeError(
                f"instrucao de transaccao nao traduzida: {primeira}. Ver a docstring "
                "de `LigacaoDoConsumo`: deixa-la passar punha a marca e o efeito em "
                "transaccoes diferentes sem dar erro"
            )
        cursor = self._ligacao.cursor()
        try:
            cursor.execute(sql, parametros)
            if cursor.description is None:
                return Resultado(contagem=cursor.rowcount)
            colunas = [coluna[0] for coluna in cursor.description]
            linhas = [
                {
                    (nome.decode() if isinstance(nome, bytes) else str(nome)): valor
                    for nome, valor in zip(colunas, linha, strict=True)
                }
                for linha in cursor.fetchall()
            ]
            return Resultado(linhas=linhas, contagem=cursor.rowcount)
        finally:
            cursor.close()


def _envelope_do_arquivo(cursor: Any, event_id: str) -> Any:
    """O envelope do `events_log` do *tenant* do contexto, ou `None` se nao houver linha."""
    cursor.execute(SQL_ENVELOPE_DO_ARQUIVO, (event_id,))
    linha = cursor.fetchone()
    return None if linha is None else linha[0]


def lag_ms(ocorrido_em: str, agora: float) -> int | None:
    """O *lag* em milissegundos, do `ocorrido_em` ate agora. `None` se nao se le.

    Mede-se do **`ocorrido_em`** e nao do `registado_em` (dicionario §3.33): o
    primeiro e quando o facto aconteceu, que e o que o cliente espera, e o
    segundo esconde o atraso entre o facto e a transaccao que o gravou.

    **Nunca devolve negativo.** O `ocorrido_em` e o relogio do **produtor** (§4)
    e pode estar a frente do nosso; um *lag* negativo num painel le-se como um
    defeito do painel. Corta-se a zero, e um relogio a frente aparece como zero
    e nao como um numero impossivel.

    `None` quando o instante nao se le: o campo e texto nao vazio pelo envelope,
    mas nada no envelope promete ISO-8601 — e uma medida que nao se mede nao se
    inventa.
    """
    try:
        instante = datetime.datetime.fromisoformat(ocorrido_em)
    except ValueError:
        return None
    if instante.tzinfo is None:
        # Sem fuso nao se sabe de que instante se fala, e assumir UTC errava por
        # uma hora em Luanda (UTC+1) — a mesma razao pela qual o §2 do
        # dicionario exige `timestamptz`.
        return None
    return max(0, int((agora - instante.timestamp()) * 1_000))


#: Quantas transaccoes de consumo correm ao mesmo tempo neste processo, *proposta* (KAM-494). Cada uma segura uma
#: ligacao enquanto o efeito abre outra (a notificacao): duas por consumo, e com as treze guardadas entre turnos sao
#: dezanove das vinte do `LIGACOES_DO_PROCESSO`. Com mais, podiam todas segurar a primeira a espera da segunda.
CONSUMOS_AO_MESMO_TEMPO: Final = 3


class ConsumidorDeEventos:
    """Os consumidores registados, e a entrega de um evento a cada um.

    As portas sao injectadas pela razao de sempre: assim a decisao testa-se
    inteira sem PostgreSQL, sem Redis e sem Outbound, e o que a *suite* do
    *gate* 8 prova e o que so a base pode provar.
    """

    def __init__(
        self,
        *,
        tabela: tuple[Consumidor, ...],
        trancas: Any,
        conversas: LeitorDeConversas,
        abrir_ligacao: Callable[[], Any],
        fila_de_mortos: FilaDeMortos,
        notificador: Notificador,
        ler_entitlement: Callable[[str, str], _Entitlement],
        contactos: handlers.PortaDeContacto | None = None,
        marcacoes: handlers.PortaDeMarcacao | None = None,
        encomendas: PortaDaEncomenda | None = None,
        metricas: MetricasDoAgr | None = None,
        aviso: Callable[[str, str], None] | None = None,
        relogio: Callable[[], float] = time.time,
        pagamento_depois_do_registo: bool = False,
        meios: bool = False,
        revisao: bool = False,
        incompletos: bool = False,
        ja_paguei: bool = False,
        comprovativo: bool = False,
        ha_outro_meio: Callable[[str, LeituraDaEncomenda], bool] | None = None,
        fora_da_janela: bool = False,
        hnd: Any | None = None,
        nota: Callable[..., bool] | None = None,
        por_confirmar: Any | None = None,
    ) -> None:
        self._tabela = tabela
        # KAM-406: um artigo em falta sem saidas activas passa a conversa a um colega. Sem o HND,
        # a omissao dele levanta `HandoffIndisponivel`, e a entrega segue a escada.
        self._hnd = ServicoDeHandoff() if hnd is None else hnd
        # KAM-475: a nota ao colega. Sem anfitriao do HND nao ha colega nenhum a quem a dar.
        self._nota = nota
        # KAM-440: a `EncomendasIncertas`. Liga-se sempre que ha COM, com a flag ou sem ela: um evento
        # que ja saiu acaba de se tratar depois de a desligar.
        self._por_confirmar = por_confirmar
        # KAM-361: a flag `KAMBA_PAGAMENTO_DEPOIS_DO_REGISTO`. Ver o `_um`.
        self._pagamento_depois_do_registo = pagamento_depois_do_registo
        # KAM-400: com a `KAMBA_MEIOS_DE_PAGAMENTO`, o aviso de pago leva o pedido e o valor.
        self._meios = meios
        self._revisao = revisao
        # KAM-403: com a `KAMBA_PAGAMENTOS_INCOMPLETOS`, os avisos do pagamento que nao fechou. A
        # `ha_outro_meio` diz se o «Outro meio» tem para onde ir, e um `False` por engano so tira o botao.
        self._incompletos = incompletos
        #: KAM-402: as instrucoes da transferencia levam o «Já paguei».
        self._ja_paguei = ja_paguei
        self._ha_outro_meio = ha_outro_meio
        #: KAM-553: a `KAMBA_AVISOS_FORA_DA_JANELA`. Le-se o pedido em todos os avisos dele, para a mensagem-modelo.
        self._fora_da_janela = fora_da_janela
        # KAM-407: com a `KAMBA_COMPROVATIVO_DA_VENDA`, o aviso de pago leva o comprovativo. **Vai com
        # ele e nao a parte**: herda a chave, as retentativas, a fila de mortos e os guardados.
        self._comprovativo = comprovativo
        self._por_par: Mapping[tuple[str, int], tuple[Consumidor, ...]] = {}
        self._versoes: Mapping[str, frozenset[int]] = {}
        self._trancas = trancas
        self._conversas = conversas
        self._abrir = abrir_ligacao
        self._consumos = asyncio.Semaphore(CONSUMOS_AO_MESMO_TEMPO)
        self._dlq = fila_de_mortos
        self._notificador = notificador
        self._ler_entitlement = ler_entitlement
        self._contactos = (
            handlers.ContactoPorLigar() if contactos is None else contactos
        )
        self._marcacoes = (
            handlers.MarcacaoPorLigar() if marcacoes is None else marcacoes
        )
        self._encomendas = EncomendaPorLigar() if encomendas is None else encomendas
        self._metricas = metricas
        self._aviso = aviso
        self._agora = relogio
        if not tabela:
            # **Um consumidor sem consumidores nao e um consumidor.** Sem esta
            # guarda, cada entrega devolvia 200 «tratado» sem escrever linha
            # nenhuma: o evento desaparecia em silencio, que e exactamente o que
            # a DLQ existe para evitar. Quem monta o processo so liga a rota se
            # houver subscricoes (`__main__.py`); sem elas, `/internal/event`
            # responde 503 e o evento fica na fila. Achado da revisao
            # adversarial.
            raise ValueError(
                "tabela de consumidores vazia: uma entrega nao teria onde ser "
                "registada, e 200 sem linha nenhuma perde o evento em silencio"
            )
        self._indexar()

    @property
    def conversas(self) -> LeitorDeConversas:
        """O leitor de conversas, que e quem tem a **unica** tomada que fica.

        Em propriedade e nao so em campo privado porque ha quem precise de a
        fechar: o `ao_encerrar` do processo. As outras duas ligacoes que este
        consumidor usa — a do consumo e a da DLQ — abrem e fecham por entrega.
        """
        return self._conversas

    def _indexar(self) -> None:
        self._por_par = por_tipo_e_versao(self._tabela)
        self._versoes = versoes_subscritas(self._tabela)

    def e_prioritario(self, tipo: str) -> bool:
        """O tipo tem prioridade sobre mensagens de conversa? Criterio 8.

        Pergunta-se **antes** de admitir: quem decide a vaga e a `Admissao`, e
        ela precisa de saber se pode usar a reserva. Deriva-se da tabela e nao
        do prefixo outra vez, para que a resposta seja a do consumidor
        registado e nao uma segunda regra a dizer o mesmo.
        """
        return any(
            consumidor.prioritario
            for consumidor in self._tabela
            if consumidor.tipo == tipo
        )

    async def entregar(self, corpo: Any, *, espera_desde: str | None = None) -> DesfechoDaEntrega:
        """Entrega um evento aos consumidores que o subscrevem.

        Levanta `EntregaInvalidaError` (400) e `EntregaPorRepetir` (503); todos
        os outros caminhos devolvem desfecho, porque um evento que foi para a
        DLQ **foi tratado** e a fila nao o deve repetir.
        """
        entrega = ler_entrega(corpo, espera_desde=espera_desde)
        envelope = await self._envelope_ou_dlq(entrega)
        if envelope is None:
            return self._contado("para_dlq")

        candidatos = self._por_par.get((envelope.tipo, envelope.versao))
        if candidatos is None:
            return await self._sem_rota(entrega, envelope)

        try:
            validar_payload(envelope.tipo, envelope.versao, envelope.payload)
        except (TipoDesconhecidoError, VersaoDesconhecidaError, PayloadInvalidoError):
            # Chegar aqui com tipo ou versao desconhecidos e impossivel — o
            # arranque confronta as subscricoes com o mesmo catalogo —, pelo
            # que o que resta e o payload fora do contrato. Trata-se como
            # envelope invalido e **nao se guarda o que foi recusado**: um
            # payload com campos a mais pode trazer qualquer coisa.
            await self._dlq.abrir_sem_envelope(
                consumidor=candidatos[0].nome,
                event_id=entrega.event_id,
                tenant_id=entrega.tenant_id,
                motivo=MOTIVO_ENVELOPE_INVALIDO,
                tentativas=entrega.tentativas,
            )
            return self._contado("para_dlq")

        # **A leitura vai a um executor**, como **todas** as idas a base deste
        # modulo — a leitura da conversa, a transaccao do consumo e a entrada na
        # DLQ: o `pg8000` e sincrono, e chama-lo na *event loop* serializava o
        # AGR inteiro na latencia da base (que tambem serve o `/internal/turn`).
        # A razao esta escrita no `conversa.py` do KAM-025, e as tres primeiras
        # versoes deste modulo abriam tres das quatro tomadas na *loop* — medido
        # pela revisao adversarial.
        activos = await asyncio.to_thread(self._activos, envelope, candidatos)
        if not activos:
            # **Marca-se, e so depois se devolve o desfecho.** Devolver 200 sem
            # linha em `events_consumed` nem em `events_dlq` punha o evento no
            # ciclo que o §6.5 descreve: o reconciliador varre o que foi
            # publicado ha mais de dez minutos **sem registo de consumo nem
            # DLQ** e re-enfileira-o de cinco em cinco minutos durante as 24 h
            # da janela. Para um *tenant* sem entitlement activo isso era um
            # ciclo silencioso por **cada** evento dele. Achado da revisao
            # adversarial, e e a mesma lacuna que o `abrir_sem_envelope` nomeia.
            #
            # A marca e por **candidato**, com efeito vazio: a `events_consumed`
            # e a janela de deduplicacao, e «este consumidor viu este evento e
            # nao tinha nada a fazer» e exactamente o que ela responde.
            for candidato in candidatos:
                await self._marcar_sem_efeito(candidato, envelope, entrega)
            return self._contado("sem_entitlement")

        desfechos: list[tuple[str, str]] = []
        for consumidor in activos:
            desfechos.append(
                (consumidor.nome, await self._um(consumidor, envelope, entrega))
            )
        # **Os candidatos sem entitlement marcam-se tambem quando ha outros
        # activos** (KAM-194). A regra de cima so os marcava quando **nenhum**
        # estava activo: um `payment.confirmed` de um *tenant* que so tem o
        # Vendedor deixava o par `(agr_servicos, event_id)` sem linha em
        # `events_consumed` nem em `events_dlq`, e o reconciliador devolvia-o
        # em todas as passagens da janela de 24 h — o lote dele e 500, e
        # enchia-se com eventos tratados em vez dos perdidos. Inofensivo
        # enquanto `evt_subscricoes` nao tinha linhas do AGR; a revisao de
        # dados do KAM-194 torna-o vivo. Achado da revisao adversarial.
        # Depois dos activos, e nao antes: uma falha deles sobe antes desta
        # marca, a entrega repete-se, e e na repeticao que estes se marcam.
        for candidato in candidatos:
            if candidato not in activos:
                await self._marcar_sem_efeito(candidato, envelope, entrega)
        return DesfechoDaEntrega(
            desfecho=_agregar(tuple(d for _, d in desfechos)),
            por_consumidor=tuple(desfechos),
        )

    async def _marcar_sem_efeito(
        self, consumidor: Consumidor, envelope: Envelope, entrega: Entrega
    ) -> None:
        """Consome o evento com efeito vazio, para o reconciliador parar.

        **Nao conta desfecho nenhum**, e isso e deliberado: quem conta e quem
        chama, uma vez por entrega. Um contador por candidato fazia uma entrega
        a dois candidatos contar dois `sem_entitlement` e o painel ler o dobro
        das entregas que houve.

        Uma falha aqui **nao** se engole: sobe, a entrega e tentada outra vez, e
        e isso que se quer — o que esta a falhar e a escrita da marca, e sem ela
        o ciclo do reconciliador volta.
        """
        await self._consumir_na_thread(consumidor, envelope, lambda _bd, _env: None)

    def _activos(
        self, envelope: Envelope, candidatos: tuple[Consumidor, ...]
    ) -> tuple[Consumidor, ...]:
        """Os consumidores cuja vertical este *tenant* tem activa.

        Os dois `registry/*.yaml` subscrevem os mesmos dois eventos de
        pagamento, e sem esta leitura um pagamento de um *tenant* que so tem o
        Vendedor era consumido tambem pelo consumidor de Servicos.

        **Isto por si nao faz «1 mensagem», e a primeira versao afirmava que
        fazia.** Um *tenant* com as **duas** verticais activas — que e
        precisamente o do *gate* da Fase 0 (ADR-012, KAM-108) — tem dois
        consumidores, e o que impede os dois de mandarem a **mesma** mensagem e
        o *handler* ser por `(vertical, tipo)` e nao por tipo: o
        `payment.confirmed` fala com o cliente pelo Vendedor, e nos Servicos a
        accao e outra — «confirma uma marcacao com sinal», escrita pelo KAM-184 e
        atras da `PortaDeMarcacao`. Achado da revisao adversarial.

        Ate aquele ticket esta nota dizia «que o KAM-047 ainda nao escreveu e que
        o desfecho `sem_accao` nomeia»: era verdade, e deixou de ser nas duas
        metades.
        """
        return tuple(
            consumidor
            for consumidor in candidatos
            if self._ler_entitlement(envelope.tenant_id, consumidor.modulo).permitido
        )

    # ------------------------------------------------------------ o envelope

    async def _envelope_ou_dlq(self, entrega: Entrega) -> Envelope | None:
        """O envelope validado, ou `None` depois de abrir entrada na DLQ.

        **Um envelope nulo le-se do arquivo** (KAM-194). E o *job* do
        reconciliador (§6.5), que repoe so com o `tenant_id`: a casca da fila
        (`eventos/ponte.ts`) nao abre ligacao a base e passa-o como veio. Sem
        esta leitura, todo o evento reposto ia para a DLQ como envelope
        invalido — o reconciliador existe precisamente para os que se
        perderam. O arquivo le-se com o contexto do *tenant* que a fila
        declarou; um envelope de outro *tenant* nao se ve (RLS) e, se se visse,
        os ponteiros recusavam-no abaixo. Sem linha, pode ser cedo (o
        publicador enfileira antes do `COMMIT` que arquiva): repete-se, e na
        ultima tentativa abre-se a DLQ sem envelope — com
        `tentativas_esgotadas`, que e o unico motivo que vem depois da escada:
        o envelope nao e invalido, nao chegou.
        """
        cru = entrega.envelope
        if cru is None:
            cru = await asyncio.to_thread(self._do_arquivo, entrega)
            if cru is None:
                if entrega.tentativas >= TENTATIVAS:
                    if self._tabela:
                        await self._dlq.abrir_sem_envelope(
                            consumidor=self._tabela[0].nome,
                            event_id=entrega.event_id,
                            tenant_id=entrega.tenant_id,
                            motivo=TENTATIVAS_ESGOTADAS,
                            tentativas=entrega.tentativas,
                            ultima_falha=ENVELOPE_EM_FALTA,
                        )
                    return None
                self._contado_so("adiado")
                raise EntregaPorRepetir(ADIAMENTO_POR_OMISSAO * 1_000, "adiado")
        try:
            envelope = ler_envelope(cru)
        except EnvelopeInvalidoError:
            await self._dlq_sem_envelope(entrega)
            return None
        if envelope.id != entrega.event_id or envelope.tenant_id != entrega.tenant_id:
            # **Os ponteiros da fila tem de bater com o envelope.** Nao e zelo:
            # sem esta verificacao, uma entrega com o `tenant_id` de B e um
            # envelope de A escrevia a linha da DLQ no *tenant* B — isto e,
            # punha o envelope de A dentro do *tenant* de B, numa coluna que
            # uma auditoria le e que fica trinta dias depois da resolucao. Por
            # isso o caminho e o `_dlq_sem_envelope`, que **nao guarda** o que
            # recusou.
            await self._dlq_sem_envelope(entrega)
            return None
        return envelope

    def _do_arquivo(self, entrega: Entrega) -> Any:
        """O envelope do `events_log`, na *thread*, ou `None` se nao houver linha."""
        return self._em_contexto(
            entrega.tenant_id, lambda cursor: _envelope_do_arquivo(cursor, entrega.event_id)
        )

    # **O `ForaDeOrdem` do KAM-006 nao se apanha aqui, e nao e esquecimento.**
    # Ele e levantado dentro da pre-condicao de estado, que este consumidor nao
    # corre (`aplica_transicao=False`): apanha-lo era escrever um `except` para
    # um caminho que nenhuma execucao alcanca, e declarar o motivo dele era uma
    # etiqueta sempre a zero. Ver `desfechos.py`. Se um dia ele chegar, cai no
    # `except Exception` e recua pela escada — o que e seguro, porque o efeito
    # nao chegou a correr.

    async def _dlq_sem_envelope(self, entrega: Entrega) -> None:
        #: O consumidor nao se sabe — nao se leu o tipo —, e a coluna e
        #: `NOT NULL`. Usa-se o nome do primeiro consumidor registado por ordem,
        #: e isso tem de ser dito: a entrada **nao** atribui culpa a essa
        #: vertical, atribui-lhe a varredura. Com a tabela vazia nao ha nome
        #: nenhum, e nesse caso nao ha consumidor para quem a DLQ sirva.
        if not self._tabela:
            return
        await self._dlq.abrir_sem_envelope(
            consumidor=self._tabela[0].nome,
            event_id=entrega.event_id,
            tenant_id=entrega.tenant_id,
            motivo=MOTIVO_ENVELOPE_INVALIDO,
            tentativas=entrega.tentativas,
        )

    async def _sem_rota(
        self, entrega: Entrega, envelope: Envelope
    ) -> DesfechoDaEntrega:
        """Criterio 3: tipo ou versao sem rota **nao** passa em silencio.

        Dois motivos e nao um, porque mandam olhar para sitios diferentes: o
        `tipo_desconhecido` e configuracao de entrega (`evt_subscricoes`,
        KAM-005) e o `versao_desconhecida` e ordem de *deploy* (§6.6,
        «consumidores antes de produtores»).

        **Vai para a DLQ com o envelope inteiro**, ao contrario do envelope
        invalido: aqui o envelope **leu-se**, o `tipo` casa a gramatica e a
        entrada e reprocessavel no dia em que o consumidor existir — que e
        precisamente o que o §6.6 quer («sem conversor, o evento fica bloqueado
        com alerta»).

        **So na ultima tentativa** (KAM-485): uma instalacao aplica a migracao que
        subscreve o tipo antes de trocar este processo, e nesses minutos quem o
        conhece ainda nao chegou. A escada do §6.4 da-lhe cerca de doze minutos.
        """
        if entrega.tentativas < TENTATIVAS:
            self._contado_so("adiado")
            raise EntregaPorRepetir(
                atraso_da_tentativa_do_consumidor(entrega.tentativas), "adiado"
            )
        motivo = (
            MOTIVO_VERSAO_DESCONHECIDA
            if envelope.tipo in self._versoes
            else MOTIVO_TIPO_DESCONHECIDO
        )
        if self._tabela:
            await self._dlq.abrir(
                # **O nome de quem o subscreve, se houver um** (KAM-429): o
                # reconciliador so repoe para um par com subscricao, e o primeiro
                # da tabela podia nao a ter para este tipo.
                consumidor=next(
                    (c.nome for c in self._tabela if c.tipo == envelope.tipo),
                    self._tabela[0].nome,
                ),
                envelope=envelope,
                motivo=motivo,
                tentativas=entrega.tentativas,
            )
        return self._contado("para_dlq")

    # -------------------------------------------------------- um consumidor

    async def _um(
        self, consumidor: Consumidor, envelope: Envelope, entrega: Entrega
    ) -> str:
        """Consome o evento para **um** consumidor, sob a tranca se houver conversa."""
        if guardados.e_dos_guardados(envelope.tipo):
            return await self._dos_guardados(consumidor, envelope, entrega)
        if incertas.e_da_incerta(envelope.tipo):
            return await self._da_incerta(consumidor, envelope, entrega)
        if handlers.DESTINATARIO_DONO in consumidor.notifica and handlers.interessa_ao_dono(envelope):
            # KAM-434: o aviso fica escrito antes de se tentar, e nada o perde a meio.
            try:
                await _ate_ao_fim(
                    lambda: self._notificador.registar_para_o_dono(
                        consumidor=consumidor.nome, envelope=envelope
                    )
                )
            except Exception as erro:
                return await self._falhou(consumidor, envelope, entrega, erro)
        if not handlers.fala_com_o_cliente(consumidor):
            # Aviso ao dono, ou accao por ligar: nao ha conversa, nao ha
            # `thread_id`, e nao ha nada para serializar. Ver o `turnos.py`.
            return await self._consumir(consumidor, envelope, entrega, conversa=None)

        encomenda: LeituraDaEncomenda | None = None
        lida: LeituraDaEncomenda | None = None
        da_referencia = handlers.e_de_referencia(envelope.tipo)
        da_preparacao = handlers.e_da_preparacao(envelope.tipo)
        if da_preparacao and handlers.motivo_calado(envelope):
            # KAM-406: a maior parte dos passos e das excepcoes nao fala com o cliente, e nao se
            # vai ao COM para isso.
            return await self._consumir(consumidor, envelope, entrega, conversa=None)
        if self._le_a_encomenda(envelope.tipo) or (
            self._fora_da_janela and envelope.tipo in handlers.AINDA_E_VERDADE
        ):
            # **A referencia le a encomenda no COM antes da tranca** (KAM-284):
            # e dela que vem o contacto, e o estado decide se se espera. Uma
            # leitura que falha segue a escada, como um contacto por resolver.
            try:
                lida = await asyncio.to_thread(self._ler_encomenda, envelope)
            except Exception as erro:
                return await self._falhou(consumidor, envelope, entrega, erro)
            encomenda = lida if self._le_a_encomenda(envelope.tipo) else None
            if da_referencia and handlers.referencia_adiada(envelope, encomenda):
                # O atraso e o da escada do §6.4, e nao o de omissao: o COM pode
                # estar ele proprio a recuar na sua escada, e cinco esperas de
                # cinco segundos acabavam na DLQ antes da primeira volta dele.
                return await self._adiar(
                    consumidor,
                    envelope,
                    entrega,
                    atraso_da_tentativa_do_consumidor(entrega.tentativas),
                )
            contact_id = lida.contact_id
        else:
            # **Na *thread* e dentro da escada** (KAM-284): a porta do contacto
            # passou a ir ao COM por HTTP, e um `httpx` sincrono na *event loop*
            # parava o `/internal/turn`; e um contacto que nao se resolve sobia
            # do `entregar` como 500, sem nunca chegar a DLQ. Achados da revisao
            # adversarial.
            try:
                contact_id = await asyncio.to_thread(
                    handlers.contacto_do_evento, envelope, self._contactos
                )
            except Exception as erro:
                return await self._falhou(consumidor, envelope, entrega, erro)
        try:
            contact_id = await self._conversas.vigente(envelope.tenant_id, contact_id)
        except Exception as erro:
            return await self._falhou(consumidor, envelope, entrega, erro)
        outro_meio = False
        if self._ha_outro_meio is not None and handlers.pede_o_meio(envelope, encomenda):
            # Antes da tranca, como a encomenda: e outra leitura no COM.
            outro_meio = await asyncio.to_thread(self._ha_outro_meio, envelope.tenant_id, encomenda)
        thread_id = thread_do_evento(envelope.tenant_id, contact_id)
        async with self._trancas.tomar(thread_id):
            if await self._conversas.vigente(envelope.tenant_id, contact_id) != contact_id:
                # Fundiu-se enquanto se esperava pela tranca, e a conversa antiga pode ter ficado.
                return await self._adiar(
                    consumidor, envelope, entrega, atraso_da_tentativa_do_consumidor(entrega.tentativas)
                )
            conversa = await self._conversas.ler(envelope.tenant_id, contact_id)
            # KAM-361. **A referencia so sai depois de a resposta anterior ter
            # saido**: a do turno que criou a encomenda («o seu pedido ficou
            # registado») ja esta emitida — a tranca garante-o —, mas a fila do
            # `outbound` pode entrega-la depois desta. Passado o tecto (KAM-492), sai
            # mesmo assim. A espera vai **dentro** do consumo: um duplicado sai
            # `duplicado` antes dela (achado 4).
            esperar = (
                self._espera(entrega)
                if self._pagamento_depois_do_registo
                and da_referencia
                and conversa is not None
                and conversa.resposta_por_entregar
                else None
            )
            return await self._consumir(
                consumidor,
                envelope,
                entrega,
                conversa=conversa,
                contact_id=contact_id,
                encomenda=encomenda,
                esperar_pela_resposta=esperar,
                outro_meio=outro_meio,
                fora_da_janela=lida if self._fora_da_janela else None,
            )

    def _espera(self, entrega: Entrega) -> Espera | None:
        return espera_de(entrega.espera_desde, tentativas=entrega.tentativas, agora=self._agora())

    def _le_a_encomenda(self, tipo: str) -> bool:
        """O texto deste aviso sai da leitura da encomenda, com as flags de agora?"""
        return (
            handlers.e_de_referencia(tipo)
            or handlers.e_da_preparacao(tipo)
            or tipo == handlers.TIPO_DA_ENTREGA
            or ((self._meios or self._comprovativo) and tipo in handlers.TIPOS_DO_PAGAMENTO)
            or ((self._revisao or self._incompletos) and tipo in handlers.TIPOS_A_REFAZER)
            or (self._incompletos and tipo in handlers.TIPOS_POR_CONCLUIR)
        )

    # ------------------------------------------- os avisos guardados (KAM-475)

    async def _dos_guardados(
        self, consumidor: Consumidor, envelope: Envelope, entrega: Entrega
    ) -> str:
        """A conversa mudou de maos, ou um aviso ficou por dar: trata o que esta guardado.

        Le-se tudo **sob a tranca** da conversa, e e o modo de agora que decide, e nao o do evento:
        um `bot` que entretanto passou a um colega da uma nota, e nao uma mensagem por cima dele.
        """
        contact_id = guardados.contacto_da_conversa(envelope)
        try:
            # KAM-482. Os guardados sao da conversa: numa fusao ela costuma mudar de contacto, e quando
            # os dois ja tinham uma, a antiga fica onde estava, com os avisos e com o colega dela.
            if await self._conversas.ler(envelope.tenant_id, contact_id) is None:
                contact_id = await self._conversas.vigente(envelope.tenant_id, contact_id)
        except Exception as erro:
            return await self._falhou(consumidor, envelope, entrega, erro)
        async with self._trancas.tomar(thread_do_evento(envelope.tenant_id, contact_id)):
            # A do aviso, e nao a mais recente do contacto: ele pode falar por dois canais da loja.
            conversa = await self._conversas.ler(
                envelope.tenant_id, contact_id, envelope.payload.get("conversation_id")
            )
            try:
                plano = await _ate_ao_fim(
                    self._planear, consumidor, envelope, entrega, contact_id, conversa
                )
            except Exception as erro:
                return await self._falhou(consumidor, envelope, entrega, erro)
            if isinstance(plano, Espera):
                # A resposta a mensagem do cliente sai primeiro.
                self._esperar(plano)
            if isinstance(plano, int):
                # Os pedidos que expiram a seguir ainda se juntam a este (KAM-477).
                return await self._adiar(consumidor, envelope, entrega, plano)
            ultima = entrega.tentativas >= TENTATIVAS
            if plano.erro is not None and plano.vazio and not ultima:
                return await self._falhou(consumidor, envelope, entrega, plano.erro)
            com_nota: list[bool] = []
            return await self._consumir(
                consumidor,
                envelope,
                entrega,
                conversa=None,
                guardado=self._efeito_do_plano(
                    consumidor, envelope, conversa, contact_id, plano, com_nota, ultima=ultima
                ),
                com_nota=com_nota,
            )

    # ------------------------------------------- a encomenda incerta (KAM-440)

    async def _da_incerta(
        self, consumidor: Consumidor, envelope: Envelope, entrega: Entrega
    ) -> str:
        """Volta a perguntar ao COM pela encomenda, e diz ao cliente como ficou.

        Pergunta-se com o contacto que confirmou, que e uma das partes da chave, e fala-se com o que
        ele for agora (KAM-482).
        """
        inicio = datetime.datetime.fromisoformat(envelope.ocorrido_em).timestamp()
        if self._agora() < inicio + incertas.DEGRAUS_S[0]:
            self._esperar(incertas.proxima_volta(inicio, self._agora()))
        contact_id = str(envelope.payload["contact_id"])
        try:
            contact_id = await self._conversas.vigente(envelope.tenant_id, contact_id)
        except Exception as erro:
            return await self._falhou(consumidor, envelope, entrega, erro)
        async with self._trancas.tomar(thread_do_evento(envelope.tenant_id, contact_id)):
            try:
                conversa = await self._conversas.ler(
                    envelope.tenant_id, contact_id, envelope.payload["conversation_id"]
                )
                plano = await _ate_ao_fim(self._planear_incerta, envelope, contact_id, conversa, inicio)
            except Exception as erro:
                return await self._falhou(consumidor, envelope, entrega, erro)
            if isinstance(plano, Espera):
                self._esperar(plano)
            com_nota: list[bool] = []

            def aplicar(bd, _envelope) -> None:
                if plano.cliente is not None:
                    self._notificador.ao_cliente(
                        consumidor=consumidor.nome,
                        # A da confirmacao, e nao a do evento: um turno repetido emite dois.
                        event_id=str(envelope.payload["tentativa_id"]),
                        tenant_id=envelope.tenant_id,
                        notificacao=plano.cliente,
                    )
                if plano.passagem is not None:
                    self._passar(envelope, plano.passagem)
                guarda = plano.guarda
                if plano.nota is not None:
                    try:
                        guarda = self._nota is None or not self._nota(
                            tenant_id=envelope.tenant_id, conversation_id=conversa.id, texto=plano.nota
                        )
                    except HandoffIndisponivel:
                        if entrega.tentativas < TENTATIVAS:
                            raise
                        guarda = True
                    if not guarda:
                        com_nota.append(True)
                if guarda:
                    # Com o dono, em pausa, ou sem conversa aberta com o colega: sai na volta (KAM-475).
                    guardados.guardar(
                        bd,
                        consumidor=consumidor.nome,
                        envelope=envelope,
                        contact_id=contact_id,
                        conversa=conversa,
                        agora=self._instante(),
                    )

            desfecho = await self._consumir(
                consumidor, envelope, entrega, conversa=None, guardado=aplicar, com_nota=com_nota
            )
            if desfecho != "duplicado":
                self._por_confirmar.avisar(plano.motivo)
            return desfecho

    def _planear_incerta(
        self, envelope: Envelope, contact_id: str, conversa, inicio: float
    ) -> incertas.Plano | Espera:
        """Pergunta ao COM e decide, na *thread*. Uma `Espera` e o degrau seguinte."""
        if self._por_confirmar is None:
            raise IncertaPorLer("sem_com")
        if conversa is None:
            raise handlers.ConversaNaoEncontrada("conversa_nao_encontrada")
        if self._em_contexto(envelope.tenant_id, lambda cursor: incertas.ha_mais_nova(cursor, envelope)):
            return incertas.Plano()
        lida = self._ler_incerta(envelope)
        agora = self._agora()
        volta = incertas.proxima_volta(inicio, agora)
        que = incertas.desfecho(lida, idade_s=agora - inicio, ha_volta=volta is not None)
        sem_destinatario = conversa.do_humano and not guardados.ha_um_colega(conversa)
        if volta is not None and (
            que == incertas.ESPERAR or conversa.resposta_por_entregar or sem_destinatario
        ):
            # O «estou a confirmar» sai primeiro, e com o dono ou em pausa a conversa pode ainda voltar.
            self._por_confirmar.avisar("proxima_tentativa")
            return volta
        if self._numero_ja_dito(que, envelope, lida, conversa):
            que = incertas.CALADO
        return incertas.planear(que, envelope=envelope, lida=lida, conversa=conversa, contact_id=contact_id)

    def _ler_incerta(self, envelope: Envelope):
        """O que o COM sabe da encomenda, ou `None` se nao respondeu."""
        payload = envelope.payload
        try:
            return self._por_confirmar.situacao(
                tenant_id=envelope.tenant_id,
                contact_id=str(payload["contact_id"]),
                draft_id=str(payload["draft_id"]),
                draft_version=int(payload["draft_version"]),
                turn_id=str(payload["tentativa_id"]),
            )
        except IncertaPorLer as erro:
            self._por_confirmar.avisar(str(erro))
            return None

    def _numero_ja_dito(self, que: str, envelope: Envelope, lida, conversa) -> bool:
        return que == incertas.REGISTADO and self._em_contexto(
            envelope.tenant_id,
            lambda cursor: incertas.numero_dito(
                cursor,
                tenant_id=envelope.tenant_id,
                conversation_id=conversa.id,
                desde=envelope.ocorrido_em,
                numero=lida.numero_publico,
            ),
        )

    def _incerta_guardada(
        self, guardado: Envelope, contact_id: str, conversa, *, ultima: bool
    ) -> handlers.AccoesDoEvento:
        """Na volta da conversa pergunta-se outra vez: o que se guardou foi a pergunta, e nao a resposta."""
        if self._por_confirmar is None:
            raise IncertaPorLer("sem_com")
        lida = self._ler_incerta(guardado)
        if lida is None and not ultima:
            raise IncertaPorLer("com_indisponivel")
        idade = self._agora() - datetime.datetime.fromisoformat(guardado.ocorrido_em).timestamp()
        que = incertas.desfecho(lida, idade_s=idade, ha_volta=False)
        if self._numero_ja_dito(que, guardado, lida, conversa):
            que = incertas.CALADO
        plano = incertas.ao_cliente(
            que, envelope=guardado, lida=lida, conversation_id=conversa.id, contact_id=contact_id
        )
        return handlers.AccoesDoEvento(cliente=plano.cliente, passagem=plano.passagem)

    def _planear(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        entrega: Entrega,
        contact_id: str,
        conversa,
    ) -> guardados.Plano | Espera | int:
        """O que fazer com o que esta guardado, na *thread*. Um inteiro e «daqui a tantos ms»."""
        if conversa is None:
            return guardados.Plano()
        com_colega = guardados.ha_um_colega(conversa)
        if (conversa.do_humano and not com_colega) or (com_colega and self._nota is None):
            return guardados.Plano()

        def ler(cursor):
            avisos = guardados.ler_guardados(
                cursor,
                tenant_id=envelope.tenant_id,
                consumidor=consumidor.nome,
                conversation_id=conversa.id,
            )
            return avisos, bool(avisos) and guardados.mensagem_por_responder(
                cursor, tenant_id=envelope.tenant_id, conversation_id=conversa.id
            )

        avisos, por_responder = self._em_contexto(envelope.tenant_id, ler)
        if not avisos:
            return guardados.Plano()

        def accoes_de(guardado: Envelope, encomenda: LeituraDaEncomenda | None):
            if incertas.e_da_incerta(guardado.tipo):
                return self._incerta_guardada(
                    guardado, contact_id, conversa, ultima=entrega.tentativas >= TENTATIVAS
                )
            subscricao = next(
                (
                    c
                    for c in self._por_par.get((guardado.tipo, guardado.versao), ())
                    if c.nome == consumidor.nome
                ),
                None,
            )
            if subscricao is None:
                return handlers.AccoesDoEvento()
            lida = encomenda if self._le_a_encomenda(guardado.tipo) else None
            return handlers.accoes_de(
                guardado,
                subscricao=subscricao,
                contact_id=contact_id,
                conversation_id=conversa.id,
                encomenda=lida,
                outro_meio=self._ha_outro_meio is not None
                and handlers.pede_o_meio(guardado, lida)
                and self._ha_outro_meio(envelope.tenant_id, lida),
                refaz=self._revisao,
                ja_paguei=self._ja_paguei,
                fora_da_janela=encomenda if self._fora_da_janela else None,
            )

        if com_colega:
            return guardados.planear_nota(
                avisos,
                ler=self._ler_encomenda,
                accoes_de=accoes_de,
                ultima=entrega.tentativas >= TENTATIVAS,
            )
        # Um cliente que nao para de escrever nao prende o aviso: passado o tecto, sai (KAM-492).
        if (por_responder or conversa.resposta_por_entregar) and (espera := self._espera(entrega)):
            return espera
        esperar_mais = entrega.tentativas < TENTATIVAS - 1
        agora = self._instante()
        de_noite = guardados.fora_do_silencio(agora) != agora
        avisos, esperam = guardados.por_sair(avisos, de_noite=de_noite)
        if esperam and not de_noite and not avisos and esperar_mais:
            return min(a.falta_s for a in esperam if a.falta_s is not None) * 1_000
        return guardados.planear_envio(
            avisos,
            ler=self._ler_encomenda,
            accoes_de=accoes_de,
            de_noite=tuple(a.event_id for a in esperam) if de_noite else (),
            por_juntar=bool(esperam) and not de_noite,
        )

    def _instante(self) -> datetime.datetime:
        return datetime.datetime.fromtimestamp(self._agora(), datetime.timezone.utc)

    def _efeito_do_plano(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        conversa,
        contact_id: str,
        plano: guardados.Plano,
        com_nota: list[bool],
        *,
        ultima: bool,
    ):
        """O plano, **dentro** da transaccao do consumo. Uma repeticao leva as mesmas chaves."""
        tenant_id = envelope.tenant_id

        def aplicar(bd, _envelope) -> None:
            for aviso, motivo in plano.calados:
                guardados.mudar(
                    bd,
                    consumidor=consumidor.nome,
                    tenant_id=tenant_id,
                    event_id=aviso.event_id,
                    estado=guardados.CALADO,
                    motivo=motivo,
                )
            if plano.falhados and not plano.vazio:
                # Os outros avisos saem ja. Este pedido segue a sua escada, num evento so dele.
                guardados.acordar(
                    bd, tenant_id=tenant_id, conversation_id=conversa.id, contact_id=contact_id
                )
            elif ultima:
                for aviso in plano.falhados:
                    guardados.mudar(
                        bd,
                        consumidor=consumidor.nome,
                        tenant_id=tenant_id,
                        event_id=aviso.event_id,
                        estado=guardados.POR_AVISAR,
                        motivo=guardados.MOTIVO_NAO_SAIU,
                    )
            if plano.nota is not None:
                # shortcut: um processo que caia entre a nota e o `COMMIT` da-a outra vez; e uma nota
                # privada a mais, e nada ao cliente. Reve-se se o HND passar a guardar a chave dela.
                try:
                    saiu = self._nota(tenant_id=tenant_id, conversation_id=conversa.id, texto=plano.nota)
                except HandoffIndisponivel:
                    # Esgotada a escada, o aviso fica por anotar e a volta do lote torna a pedir a nota:
                    # uma entrada na fila de mortos por cada volta nao dizia mais nada.
                    if not ultima:
                        raise
                    saiu = False
                if saiu:
                    guardados.anotar(
                        bd, consumidor=consumidor.nome, tenant_id=tenant_id, event_ids=plano.anotados
                    )
                    com_nota.append(True)
            if plano.de_noite:
                guardados.esperar_pela_manha(
                    bd,
                    consumidor=consumidor.nome,
                    tenant_id=tenant_id,
                    event_ids=plano.de_noite,
                    agora=self._instante(),
                )
            if plano.por_juntar:
                # Este evento consome-se: os que ainda esperam pelos outros levam um deles.
                guardados.acordar(
                    bd, tenant_id=tenant_id, conversation_id=conversa.id, contact_id=contact_id
                )
            for envio in plano.envios:
                self._enviar_guardado(bd, consumidor, tenant_id, conversa, envio)

        return aplicar

    def _enviar_guardado(self, bd, consumidor: Consumidor, tenant_id: str, conversa, envio) -> None:
        aviso, accoes = envio.aviso, envio.accoes
        try:
            if accoes.cliente is not None:
                self._notificador.ao_cliente(
                    consumidor=consumidor.nome,
                    event_id=aviso.event_id,
                    tenant_id=tenant_id,
                    notificacao=accoes.cliente,
                    supressoes=aviso.supressoes,
                )
            elif conversa.janela_fechada:
                self._sem_passar(consumidor.nome, aviso.event_id, tenant_id, accoes, aviso.supressoes)
            else:
                self._passar(aviso.envelope, accoes.passagem)
        except NotificacaoNaoEntregue:
            # Nao vai a fila de mortos: o evento dele ja se consumiu, e a linha diz a loja que
            # avise o cliente.
            for por_avisar in (aviso, *envio.juntos):
                guardados.mudar(
                    bd,
                    consumidor=consumidor.nome,
                    tenant_id=tenant_id,
                    event_id=por_avisar.event_id,
                    estado=guardados.POR_AVISAR,
                    motivo=guardados.MOTIVO_JANELA,
                )
            return
        for junto in envio.juntos:
            guardados.juntar(
                bd,
                consumidor=consumidor.nome,
                tenant_id=tenant_id,
                aviso=junto,
                junto_a=aviso.event_id,
            )
        guardados.saiu(
            bd,
            consumidor=consumidor.nome,
            tenant_id=tenant_id,
            event_id=aviso.event_id,
            tipo=aviso.tipo,
            order_id=aviso.order_id,
            excepcao=guardados.excepcao_de(aviso),
        )

    def _em_contexto(self, tenant_id: str, trabalho: Callable[[Any], Any]) -> Any:
        """Uma transaccao curta com o contexto do *tenant*, na *thread*."""
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                return trabalho(cursor)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — o desfecho e o que importa
                pass

    def _ler_encomenda(self, envelope: Envelope) -> LeituraDaEncomenda:
        """A encomenda do evento, pelo `order_id` do *payload*, na *thread*.

        O `order_id` e campo obrigatorio do contrato e o `validar_payload` ja
        correu; o tenant e o do envelope validado, nunca o do *payload*.
        """
        return self._encomendas.ler(
            tenant_id=envelope.tenant_id,
            order_id=str(envelope.payload.get("order_id", "")),
            event_id=envelope.id,
        )

    async def _consumir(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        entrega: Entrega,
        *,
        conversa,
        contact_id: str | None = None,
        encomenda: LeituraDaEncomenda | None = None,
        esperar_pela_resposta: Espera | None = None,
        outro_meio: bool = False,
        fora_da_janela: LeituraDaEncomenda | None = None,
        guardado: Callable[[Any, Any], None] | None = None,
        com_nota: list[bool] | None = None,
    ) -> str:
        """A transaccao do KAM-006, com o efeito deste ticket dentro dela."""
        do_humano = conversa is not None and conversa.do_humano
        # KAM-478: um contacto sem conversa, num aviso que falava com ele. KAM-477: um pedido que
        # expirou guarda-se mesmo em `bot`, a espera dos outros e da hora.
        ao_cliente = contact_id is not None and not handlers.motivo_calado(envelope)
        sem_conversa = ao_cliente and conversa is None
        guarda = ao_cliente and (sem_conversa or do_humano or guardados.junta_se(envelope.tipo))
        credor = handlers.accao_por_ligar(consumidor.vertical, envelope.tipo)
        efeito = self._efeito(
            consumidor,
            envelope,
            conversa=conversa,
            contact_id=contact_id,
            guarda=guarda,
            encomenda=encomenda,
            tentativa=entrega.tentativas,
            outro_meio=outro_meio,
            fora_da_janela=fora_da_janela,
        )
        if guardado is not None:
            efeito = guardado
        if esperar_pela_resposta is not None:

            def _esperar(_bd, _envelope, _espera=esperar_pela_resposta):
                raise _EsperarPelaResposta(_espera)

            efeito = _esperar

        try:
            resultado = await self._consumir_na_thread(consumidor, envelope, efeito)
        except _EsperarPelaResposta as a_espera:
            self._esperar(a_espera.espera)
        except Adiar as adiamento:
            return await self._adiar(consumidor, envelope, entrega, adiamento.atraso_ms)
        except NotificacaoNaoEntregue:
            # **Nao e uma falha e nao se repete.** A janela esta fechada e nao ha
            # *template* aprovado: a mensagem nao pode sair hoje nem daqui a
            # treze minutos. Vai para a DLQ, onde fica visivel e
            # **reprocessavel** no dia em que o KAM-024 a aprovar — e o `efeito`
            # levantou **dentro** da transaccao, pelo que o `ROLLBACK` levou a
            # marca com ele e nao ha marca sem efeito.
            if conversa is not None and contact_id is not None:
                # KAM-475: e ate la a loja ve no painel que o cliente esta por avisar.
                try:
                    await _ate_ao_fim(
                        self._em_contexto,
                        envelope.tenant_id,
                        lambda cursor: guardados.ficou_por_avisar(
                            cursor,
                            consumidor=consumidor.nome,
                            envelope=envelope,
                            contact_id=contact_id,
                            conversation_id=conversa.id,
                        ),
                    )
                except Exception as erro:
                    return await self._falhou(consumidor, envelope, entrega, erro)
            await self._dlq.abrir(
                consumidor=consumidor.nome,
                envelope=envelope,
                motivo=MOTIVO_SEM_TEMPLATE,
                tentativas=entrega.tentativas,
            )
            return self._contado_so("para_dlq")
        except Exception as erro:
            return await self._falhou(consumidor, envelope, entrega, erro)

        if resultado.desfecho == "aplicado":
            self._medir_lag(consumidor, envelope)
            # O `aplicado` do KAM-006 diz que a marca e o efeito passaram; qual
            # foi o efeito e deste ticket: um aviso que nao saiu, porque a
            # conversa nao esta com o assistente, conta como `guardado` (KAM-475).
            # O `entregue_ao_hnd` so se conta quando a nota ao colega saiu: ver o
            # `_dos_guardados`. Um `duplicado` fica `duplicado`: nao houve efeito.
            if guarda:
                return self._contado_so("guardado")
            if com_nota:
                return self._contado_so("entregue_ao_hnd")
            if credor is not None:
                return self._contado_so("sem_accao")
        return self._contado_so(resultado.desfecho)

    async def _consumir_na_thread(self, consumidor: Consumidor, envelope: Envelope, efeito):
        """O `_correr_consumo` numa *thread*, `CONSUMOS_AO_MESMO_TEMPO` de cada vez."""
        async with self._consumos:
            # **O `to_thread` nao cancela a *thread***: sem a espera do `_ate_ao_fim`, o
            # `await` levantava, o `finally` fechava a tomada, e a *thread*
            # ficava a meio da transaccao do `consumir` sobre uma tomada
            # fechada — com a marca inserida e o efeito possivelmente ja
            # enfileirado. E o tratamento do `checkpointer.py` do KAM-026.
            return await _ate_ao_fim(self._correr_consumo, consumidor, envelope, efeito)

    def _correr_consumo(self, consumidor: Consumidor, envelope: Envelope, efeito):
        """A transaccao, na *thread*: abre a tomada, consome, e fecha-a sempre.

        **A tomada abre aqui e nao na *event loop***, e a primeira versao
        abria-a lá: um `connect` do `pg8000` e uma ida a rede com apresentacao e
        autenticacao. Medido pela revisao adversarial, e contra o que a
        *docstring* deste modulo afirmava.
        """
        ligacao = self._abrir()
        try:
            return consumir(
                OpcoesDoConsumo(
                    bd=LigacaoDoConsumo(ligacao),
                    consumer=consumidor.nome,
                    envelope=envelope.como_mapa(),
                    exige_ordem=consumidor.exige_ordem,
                    # **O AGR nao aplica transicao nenhuma** (dicionario §3.33):
                    # quem transita a encomenda e o COM (`03` §6) e quem decide
                    # o pagamento e o PAY (ADR-013). Sem isto, o consumo de
                    # `payment.confirmed` levantava `MaquinaEmFalta` — ou, com
                    # uma maquina sobre uma tabela de encomendas que o KAM-041
                    # ainda nao escreveu, adiava seis vezes e mandava para a DLQ
                    # **todos** os pagamentos confirmados.
                    aplica_transicao=False,
                ),
                efeito,
            )
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — o desfecho e o que importa
                pass

    def _efeito(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        *,
        conversa,
        contact_id: str | None,
        guarda: bool,
        encomenda: LeituraDaEncomenda | None = None,
        tentativa: int = 1,
        outro_meio: bool = False,
        fora_da_janela: LeituraDaEncomenda | None = None,
    ):
        """O efeito que corre **dentro** da transaccao do consumo.

        O cliente SQL que recebe serve so a `held_notices` (KAM-475): o aviso
        que se guarda, ou o que deixou de estar por dar, escreve-se na transaccao
        da marca. Os outros efeitos vao por portas — o Outbound, o HND e, na
        confirmacao da marcacao com sinal (KAM-184), a agenda, que vive no modulo
        `servicos` do outro lado da fronteira do ADR-009.
        """

        def avisar_o_dono(bd) -> None:
            # KAM-434: juntar os avisos ao dono adia a entrega, e um cliente nao espera por isso.
            espera = not handlers.fala_com_o_cliente(consumidor)
            self._notificador.ao_dono(
                bd=bd,
                tenant_id=envelope.tenant_id,
                tentativa=tentativa if espera else TENTATIVAS,
            )

        def aplicar(_bd, _envelope) -> None:
            # **Nao ha aqui guarda para a accao por ligar, e isso e uma
            # correccao.** A primeira versao tinha uma — `if credor is not
            # None: return` —, e a prova por mutacao mediu que ela **nao mudava
            # nada**: o `accoes_de` ja devolve accoes vazias para um par de
            # `ACCOES_POR_LIGAR`, porque o `fala_com_o_cliente` responde `False`
            # e o `notifica` da subscricao esta vazio. A mutacao que a apagava
            # sobreviveu, que e como se descobre codigo morto. O que decide o desfecho
            # `sem_accao` e o `credor` do `_consumir`, e esse tem mutacao que o
            # mata.
            if handlers.tem_accao_de_marcacao(consumidor.vertical, envelope.tipo):
                # **A accao do KAM-184**, e e por ela que o desfecho destes dois
                # pares deixou de ser `sem_accao`. Nao se liga ao `accoes_de`: o
                # `AccoesDoEvento` e quem **se avisa** (cliente, dono), e uma
                # confirmacao de marcacao nao avisa ninguem — meter um terceiro
                # campo la dentro obrigava toda a notificacao a saber de agendas.
                #
                # **Corre ANTES do ramo do `do_humano`, e a ordem e uma
                # correccao da revisao adversarial.** Escrita depois dele, a
                # confirmacao era saltada por um `return` quando a conversa
                # estivesse com um humano: o evento consumia-se com
                # `entregue_ao_hnd`, uma linha em `events_consumed`, **zero** na
                # DLQ, e a marcacao de quem pagou ficava em `hold` ate expirar —
                # a «marca sem efeito» que este modulo existe para nao ter. E
                # nao e so a ordem que estava errada: um humano com a palavra
                # decide **a quem se fala** (o HND em vez do cliente), e nao se
                # o negocio acontece. Hoje o ramo e inalcancavel para estes dois
                # pares — sem `notifica` nao se le conversa nenhuma, logo
                # `do_humano` e sempre falso —, mas bastava uma linha de
                # `notifica` no `registry/` para o alcancar, e o arranque
                # aceita-a: a terceira guarda do `exigir_handlers` recusa
                # credor **com** efeito, nao efeito com destinatario.
                #
                # O valor devolvido nao se liga a nada, e isso e deliberado: o
                # artefacto fica na agenda, e distinguir no painel «confirmou» de
                # «esta encomenda nao tinha marcacao» e uma etiqueta nova numa
                # metrica — credor **KAM-080**, que e quem tem as metricas e os
                # alertas, e nao se inventa aqui.
                handlers.confirmar_marcacao_com_sinal(envelope, self._marcacoes)
            calado = conversa is not None and conversa.do_humano and handlers.motivo_calado(envelope)
            if guarda and conversa is None:
                guardados.sem_conversa(
                    _bd, consumidor=consumidor.nome, envelope=envelope, contact_id=contact_id
                )
            elif guarda:
                # Criterio 5: a conversa nao esta com o assistente, e ele nao
                # fala por cima de quem a tem. O evento consome-se, e o aviso
                # **guarda-se na mesma transaccao** (KAM-475): o colega sabe dele
                # por uma nota, e o cliente recebe-o na volta.
                guardados.guardar(
                    _bd,
                    consumidor=consumidor.nome,
                    envelope=envelope,
                    contact_id=contact_id,
                    conversa=conversa,
                    agora=self._instante(),
                )
            if guarda or calado:
                # KAM-343: um cancelamento que nao fala com o cliente tambem nao interrompe o colega
                # (o do proprio dono, por exemplo), e por isso nao se guarda.
                # KAM-434: quem tem a palavra na conversa do cliente nao cala o aviso ao dono.
                if handlers.DESTINATARIO_DONO in consumidor.notifica and handlers.interessa_ao_dono(envelope):
                    avisar_o_dono(_bd)
                return
            accoes = handlers.accoes_de(
                envelope,
                subscricao=consumidor,
                contact_id=contact_id,
                conversation_id=None if conversa is None else conversa.id,
                encomenda=encomenda,
                outro_meio=outro_meio,
                refaz=self._revisao,
                ja_paguei=self._ja_paguei,
                fora_da_janela=fora_da_janela,
            )
            # Um evento que se repete depois de o envio o ter calado: a primeira chave ja se gastou.
            supressoes = (
                0
                if accoes.cliente is None and accoes.em_vez_da_passagem is None
                else guardados.supressoes_de(
                    _bd, consumidor=consumidor.nome, tenant_id=envelope.tenant_id, event_id=envelope.id
                )
            )
            if accoes.cliente is not None:
                self._notificador.ao_cliente(
                    consumidor=consumidor.nome,
                    event_id=envelope.id,
                    tenant_id=envelope.tenant_id,
                    notificacao=accoes.cliente,
                    supressoes=supressoes,
                )
            if accoes.passagem is not None:
                if conversa is not None and conversa.janela_fechada:
                    self._sem_passar(consumidor.nome, envelope.id, envelope.tenant_id, accoes, supressoes)
                else:
                    self._passar(envelope, accoes.passagem)
            if accoes.cliente is not None or accoes.passagem is not None:
                guardados.saiu(
                    _bd,
                    consumidor=consumidor.nome,
                    tenant_id=envelope.tenant_id,
                    event_id=envelope.id,
                    tipo=envelope.tipo,
                    order_id=guardados.pedido_do_evento(envelope),
                    excepcao=envelope.payload.get("excepcao"),
                )
            if accoes.dono_por is not None:
                avisar_o_dono(_bd)

        return aplicar

    def _sem_passar(
        self, consumidor: str, event_id: str, tenant_id: str, accoes: handlers.AccoesDoEvento, supressoes: int
    ) -> None:
        """Com a janela fechada a conversa nao passa: ia para um colega sem o cliente saber porque.

        Sai a mensagem-modelo (KAM-553), e o toque nela mostra o pedido, com «Falar com um colega». Sem
        mensagem nenhuma, a loja ve que o cliente esta por avisar.
        """
        if accoes.em_vez_da_passagem is None:
            raise NotificacaoNaoEntregue(MOTIVO_SEM_TEMPLATE)
        self._notificador.ao_cliente(
            consumidor=consumidor,
            event_id=event_id,
            tenant_id=tenant_id,
            notificacao=accoes.em_vez_da_passagem,
            supressoes=supressoes,
        )

    def _passar(self, envelope: Envelope, passagem: Passagem) -> None:
        """Passa a conversa a um colega (KAM-406). Uma re-entrega abre a mesma passagem.

        O texto envia-o o HND, depois de aceitar: uma resposta do bot, numa conversa que ja e do
        colega, ficava calada pelo guarda.
        """
        thread_id = thread_do_evento(envelope.tenant_id, passagem.contact_id)
        try:
            self._hnd.abrir(
                handoff_id=id_estavel("handoff", f"{thread_id}:{envelope.id}"),
                tenant_id=envelope.tenant_id,
                contact_id=passagem.contact_id,
                conversation_id=passagem.conversation_id,
                motivo=passagem.motivo,
                resumo=passagem.resumo,
                mensagem=passagem.mensagem,
                event_id=envelope.id,
            )
        except ConversaPausadaPelaPlataforma:
            # A plataforma pausou e ja avisou o cliente de que a loja responde. A falta continua a
            # vista no painel, e repetir nao mudava nada.
            return

    def mensagem_ainda_vale(self, *, tenant_id: str, event_id: str, mensagem_sha256: str) -> bool:
        """A passagem que este evento pediu ainda se pedia com o mesmo texto? (KAM-476)

        O HND pergunta-o quando a abre mais tarde do que devia. Faz-se a leitura outra vez e
        compara-se: um texto que mudou, por pouco que seja, ja nao vale. Levanta quando nao se sabe.
        Chama-se na *thread*.
        """
        cru = self._em_contexto(tenant_id, lambda cursor: _envelope_do_arquivo(cursor, event_id))
        if cru is None:
            return False
        envelope = ler_envelope(cru)
        if envelope.id != event_id or envelope.tenant_id != tenant_id:
            return False
        return any(
            hashlib.sha256(passagem.mensagem.encode("utf-8")).hexdigest() == mensagem_sha256
            for passagem in self._passagens_de_agora(envelope)
        )

    def _passagens_de_agora(self, envelope: Envelope) -> list[Passagem]:
        """As passagens que este evento pedia se chegasse agora."""
        # So o texto interessa: o contacto e a conversa sao os da passagem, que ja esta aberta.
        quem = {"contact_id": envelope.id, "conversation_id": envelope.id}
        if incertas.e_da_incerta(envelope.tipo):
            if self._por_confirmar is None:
                raise IncertaPorLer("sem_com")
            if self._em_contexto(envelope.tenant_id, lambda cursor: incertas.ha_mais_nova(cursor, envelope)):
                return []
            lida = self._ler_incerta(envelope)
            idade = self._agora() - datetime.datetime.fromisoformat(envelope.ocorrido_em).timestamp()
            que = incertas.desfecho(lida, idade_s=idade, ha_volta=False)
            passagens = [incertas.ao_cliente(que, envelope=envelope, lida=lida, **quem).passagem]
        elif self._le_a_encomenda(envelope.tipo):
            encomenda = self._ler_encomenda(envelope)
            passagens = [
                handlers.accoes_de(
                    envelope,
                    subscricao=c,
                    encomenda=encomenda,
                    refaz=self._revisao,
                    ja_paguei=self._ja_paguei,
                    **quem,
                ).passagem
                for c in self._por_par.get((envelope.tipo, envelope.versao), ())
            ]
        else:
            return []
        return [p for p in passagens if p is not None]

    # ------------------------------------------------------- retentativa e DLQ

    def _esperar(self, espera: Espera) -> NoReturn:
        """Volta mais tarde sem ser por falha: nao conta como tentativa, e nunca abre a DLQ."""
        self._contado_so("adiado")
        raise EntregaPorRepetir(espera.atraso_ms, "adiado", espera.desde)

    async def _adiar(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        entrega: Entrega,
        atraso_ms: int,
    ) -> str:
        if entrega.tentativas >= TENTATIVAS:
            await self._dlq.abrir(
                consumidor=consumidor.nome,
                envelope=envelope,
                motivo=TENTATIVAS_ESGOTADAS,
                tentativas=entrega.tentativas,
                ultima_falha=PRECONDICAO_POR_CUMPRIR,
            )
            return self._contado_so("para_dlq")
        self._contado_so("adiado")
        raise EntregaPorRepetir(atraso_ms, "adiado")

    async def _falhou(
        self,
        consumidor: Consumidor,
        envelope: Envelope,
        entrega: Entrega,
        erro: Exception,
    ) -> str:
        """Qualquer outro erro: recua pela escada e, esgotada, abre a DLQ.

        A entrada leva o **codigo** do erro (KAM-456), e nunca a mensagem dele.

        **O atraso vem da escada do §6.4 e nao do erro.** Quem o calcula e o
        `atraso_da_tentativa_do_consumidor` do KAM-006, com a tentativa em curso;
        escrever um numero aqui era uma segunda escada a divergir da primeira.
        """
        if entrega.tentativas >= TENTATIVAS:
            await self._dlq.abrir(
                consumidor=consumidor.nome,
                envelope=envelope,
                motivo=TENTATIVAS_ESGOTADAS,
                tentativas=entrega.tentativas,
                ultima_falha=codigo_da_falha(erro),
            )
            return self._contado_so("para_dlq")
        self._contado_so("adiado")
        raise EntregaPorRepetir(
            atraso_da_tentativa_do_consumidor(entrega.tentativas), "falhou"
        )

    # ------------------------------------------------------------- metricas

    def _medir_lag(self, consumidor: Consumidor, envelope: Envelope) -> None:
        """O *lag* do evento que **acabou de ser aplicado**, por consumidor.

        So no `aplicado`: o *lag* de um duplicado mede o tempo ate uma entrega
        que nao fez nada, e um painel que os misturasse via o p99 subir sem que
        cliente nenhum tivesse esperado mais.
        """
        medida = lag_ms(envelope.ocorrido_em, self._agora())
        if medida is not None and self._metricas is not None:
            self._metricas.medir(METRICA_EVT_LAG, medida, consumidor.nome)

    def _contado(self, desfecho: str) -> DesfechoDaEntrega:
        """Conta e devolve o desfecho agregado de uma entrega sem consumidores."""
        self._contado_so(desfecho)
        return DesfechoDaEntrega(desfecho=desfecho)

    def _contado_so(self, desfecho: str) -> str:
        if desfecho not in DESFECHOS_DO_EVENTO:
            raise ValueError(f"desfecho fora da lista fechada: {desfecho!r}")
        if self._metricas is not None:
            self._metricas.contar(METRICA_EVT_CONSUMIDOS, desfecho)
        if self._aviso is not None and desfecho in DESFECHOS_QUE_AVISAM:
            self._aviso("evt_entrega", desfecho)
        return desfecho


async def _ate_ao_fim(funcao: Callable[..., Any], *args: Any) -> Any:
    """`to_thread` que, cancelado, espera pela *thread*: ver o `_consumir`."""
    tarefa = asyncio.ensure_future(asyncio.to_thread(funcao, *args))
    try:
        return await asyncio.shield(tarefa)
    except asyncio.CancelledError:
        await asyncio.wait([tarefa])
        raise


#: A ordem de gravidade de um desfecho, para agregar varios consumidores.
#: O agregado e o **pior**, e nao o primeiro: uma entrega em que um consumidor
#: aplicou e outro foi para a DLQ nao e uma entrega aplicada.
_GRAVIDADE: Final = (
    "para_dlq",
    "adiado",
    "sem_entitlement",
    # **O `sem_accao` e mais grave do que o `entregue_ao_hnd`**, e a ordem nao e
    # arbitraria: o segundo quer dizer «avisou-se quem tinha de ser avisado» e o
    # primeiro quer dizer «ninguem foi avisado, e ha um ticket a deve-lo». Numa
    # entrega as duas verticais, o agregado tem de ser o que manda olhar.
    "sem_accao",
    "guardado",
    "entregue_ao_hnd",
    "aplicado",
    "duplicado",
)


def _agregar(desfechos: tuple[str, ...]) -> str:
    """O pior desfecho de um conjunto. Com um so, e ele."""
    for desfecho in _GRAVIDADE:
        if desfecho in desfechos:
            return desfecho
    raise ValueError(f"desfechos desconhecidos: {desfechos!r}")
