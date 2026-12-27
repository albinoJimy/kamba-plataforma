"""Uma base falsa para a subscricao de eventos (KAM-038).

Nao e uma base de dados: e o **minimo** que a decisao deste ticket pergunta a
uma, com as tres propriedades que a decisao depende e sem nenhuma que ela nao
use. As tres, por extenso, porque sao elas que tornam a bateria honesta:

1. **`ON CONFLICT (consumer, event_id) DO NOTHING` nao escreve duas vezes.** O
   `_trinco` serializa a leitura e a escrita da marca. Sem isso, cinco entregas
   em paralelo escreviam cinco linhas e o criterio 2 passava por nao haver
   corrida nenhuma.

   **E isto NAO e o que o indice unico da `0005` faz, e a diferenca importa.**
   No PostgreSQL um segundo `INSERT ... ON CONFLICT DO NOTHING` **bloqueia** ate
   a primeira transaccao confirmar ou desfazer; aqui a marca e visivel antes do
   `COMMIT`, e so o `rollback` a retira. Consequencia: se a primeira transaccao
   reverter, nesta base os outros quatro ja responderam «duplicado» **sem
   efeito** e a marca desaparece — o evento fica sem efeito em nenhum; no
   servidor real o segundo esperava, inseria e corria o efeito. A propriedade
   «cinco entregas concorrentes, um efeito» **sob corrida a serio** prova-se em
   `db/tests_agr/test_eventos.py`, com cinco ligacoes. A primeira versao desta
   nota afirmava a equivalencia; achado da revisao adversarial.
2. **A RLS e por `app.tenant_id`.** Cada ligacao guarda o contexto que lhe foi
   posto, e as leituras **filtram por ele**. Sem isso, o envelope forjado do
   criterio 4 encontrava a conversa de outro *tenant* e o teste media o
   predicado da consulta em vez do isolamento.
3. **O `rowcount` de um `INSERT ... DO NOTHING` e zero quando nao escreve.** E
   esse zero que o `consumir` do KAM-006 le como «duplicado».

O que ela **nao** faz, e fica dito para que ninguem leia esta bateria como
prova do que nao prova: nao interpreta SQL (compara cadeias), nao tem
transaccoes a serio (o `rollback` desfaz o que esta marcado nesta transaccao e
mais nada), e nao tem indices parciais. A prova de que o SQL **corre** e da
*suite* do *gate* 8, contra PostgreSQL.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from typing import Any

from kamba_agr.encomenda_incerta import TIPO_DA_INCERTA
from kamba_agr.eventos import guardados, incertas
from kamba_agr.eventos.consultas import SQL_ABRIR_DLQ, SQL_CONTACTO_VIGENTE, SQL_CONVERSA_DO_CONTACTO
from kamba_core.eventos.consumo import SQL_MARCAR_CONSUMIDO, SQL_ULTIMO_SEQ
from kamba_core.eventos.entrega import SQL_ENVELOPE_DO_ARQUIVO


#: O principio das instrucoes do `guardados.py` (KAM-475).
_DOS_GUARDADOS = tuple(
    sql.strip()
    for sql in (
        guardados.SQL_GUARDAR, guardados.SQL_EMITIR_GUARDADO, guardados.SQL_GUARDADOS, guardados.SQL_MUDAR,
        guardados.SQL_SUBSTITUIR, guardados.SQL_ANOTAR, guardados.SQL_MENSAGEM_POR_RESPONDER,
        guardados.SQL_SEM_CONVERSA, guardados.SQL_JUNTAR, guardados.SQL_ESPERAR,
        guardados.SQL_SUPRESSOES,
    )
)


@dataclass
class LinhaDaConversa:
    """O que a `platform.conversations` tem de ter para este ticket."""

    id: str
    tenant_id: str
    contact_id: str
    modo: str = "bot"
    handoff_a_espera: bool = False
    last_inbound_at: float | None = None
    #: KAM-361: a `EXISTS` da `agent_replies` por entregar, ja calculada.
    resposta_por_entregar: bool = False
    janela_fechada: bool = False


@dataclass
class Servidor:
    """O estado partilhado por todas as ligacoes. E a «base»."""

    conversas: list[LinhaDaConversa] = field(default_factory=list)
    consumidos: dict[tuple[str, str], dict] = field(default_factory=dict)
    dlq: list[dict] = field(default_factory=list)
    #: `(tenant_id, modulo) -> permitido`. A omissao permite, e a bateria que
    #: mede a recusa poe o par a `False`: o que esta classe modela e a resposta
    #: da base, e falhar fechada e do `check_entitlement` e nao daqui.
    entitlements: dict[tuple[str, str], bool] = field(default_factory=dict)
    #: Quantas ligacoes se abriram e quantas se fecharam. Uma diferenca que
    #: cresce e uma fuga de tomadas.
    abertas: int = 0
    fechadas: int = 0
    #: O `events_log`: `event_id -> envelope` (KAM-194). Le-se com a RLS: so o
    #: envelope do *tenant* do contexto aparece.
    arquivo: dict[str, dict] = field(default_factory=dict)
    #: A `platform.held_notices` (KAM-475): `(tenant_id, consumer, event_id) -> linha`.
    guardados: dict[tuple[str, str, str], dict] = field(default_factory=dict)
    #: Os contactos que existem sem conversa (KAM-478): `(tenant_id, contact_id)`.
    contactos: set[tuple[str, str]] = field(default_factory=set)
    #: O `now()` da base, para o `sai_apos` (KAM-477). O mesmo instante do relogio dos ensaios.
    agora: float = 1_793_000_000.0
    #: Os `conversation.notice_held` emitidos, pelos argumentos.
    emitidos: list[tuple] = field(default_factory=list)
    #: A ultima mensagem do cliente e recente e sem resposta do assistente (KAM-475).
    mensagem_por_responder: bool = False
    #: Os contactos que se fundiram: `antigo -> o que ficou` (KAM-482).
    fundidos: dict[str, str] = field(default_factory=dict)
    #: O que ja se disse ao cliente, para o numero que nao se repete (KAM-440): `(quando, texto)`.
    ditas: list[tuple[str, str]] = field(default_factory=list)
    trinco: threading.Lock = field(default_factory=threading.Lock)

    def abrir(self) -> "LigacaoFalsa":
        # Sob o trinco: as ligacoes abrem em *threads* (tudo o que toca a base
        # vai a um executor), e um contador de fugas com corrida nao conta
        # fugas. Achado da revisao adversarial.
        with self.trinco:
            self.abertas += 1
        return LigacaoFalsa(self)


class CursorFalso:
    def __init__(self, ligacao: "LigacaoFalsa") -> None:
        self._ligacao = ligacao
        self._linhas: list[tuple] = []
        self.description: list[tuple] | None = None
        self.rowcount = 0
        self.fechado = False

    def execute(self, sql: str, parametros: tuple = ()) -> None:
        self._ligacao.sql.append(sql)
        texto = sql.strip()
        if "set_config" in texto:
            self._ligacao.tenant = str(parametros[0])
            self._uma_linha([("set_config",)], [(str(parametros[0]),)])
            return
        if texto == SQL_MARCAR_CONSUMIDO.strip():
            self._marcar(parametros)
            return
        if texto == SQL_ULTIMO_SEQ.strip():
            self._ultimo_seq(parametros)
            return
        if texto == SQL_ABRIR_DLQ.strip():
            self._dlq(parametros)
            return
        if texto == SQL_ENVELOPE_DO_ARQUIVO.strip():
            envelope = self._ligacao.servidor.arquivo.get(str(parametros[0]))
            visivel = envelope is not None and envelope.get("tenant_id") == self._ligacao.tenant
            self._uma_linha([("envelope",)], [(envelope,)] if visivel else [])
            return
        if texto == SQL_CONVERSA_DO_CONTACTO.strip():
            self._conversa(parametros)
            return
        if texto == SQL_CONTACTO_VIGENTE.strip():
            contacto = str(parametros[0])
            while contacto in self._ligacao.servidor.fundidos:
                contacto = self._ligacao.servidor.fundidos[contacto]
            self._uma_linha([("contacto",)], [(contacto,)])
            return
        if texto.startswith(_DOS_GUARDADOS):
            self._dos_guardados(texto, tuple(parametros))
            return
        if texto == incertas.SQL_NUMERO_DITO.strip():
            _, _, desde, numero = parametros
            ditas = self._ligacao.servidor.ditas
            self._uma_linha([("exists",)], [(any(q >= desde and numero in t for q, t in ditas),)])
            return
        if texto == incertas.SQL_HA_MAIS_NOVA.strip():
            self._ha_mais_nova(parametros)
            return
        if "platform.entitlements" in texto or "entitlement" in texto.lower():
            self._entitlement(parametros)
            return
        raise AssertionError(f"SQL que a base falsa nao conhece:\n{sql}")

    # ------------------------------------------------------------- tabelas

    def _marcar(self, parametros: tuple) -> None:
        consumer, event_id = str(parametros[0]), str(parametros[1])
        with self._ligacao.servidor.trinco:
            if (consumer, event_id) in self._ligacao.servidor.consumidos:
                self.rowcount = 0
            else:
                self._ligacao.servidor.consumidos[(consumer, event_id)] = {
                    "consumer": consumer,
                    "event_id": event_id,
                    "tenant_id": str(parametros[2]),
                    "agregado_tipo": parametros[3],
                    "agregado_id": parametros[4],
                    "agregado_seq": parametros[5],
                }
                self._ligacao.marcadas.append((consumer, event_id))
                self.rowcount = 1
        self.description = None
        self._linhas = []

    def _ultimo_seq(self, parametros: tuple) -> None:
        consumer, tipo, identificador, excluir = (str(p) for p in parametros)
        valores = [
            linha["agregado_seq"]
            for (c, e), linha in self._ligacao.servidor.consumidos.items()
            if c == consumer
            and str(linha["agregado_tipo"]) == tipo
            and str(linha["agregado_id"]) == identificador
            and e != excluir
        ]
        self._uma_linha([("ultimo",)], [(max(valores) if valores else None,)])

    def _dlq(self, parametros: tuple) -> None:
        consumer, event_id = str(parametros[0]), str(parametros[1])
        ja_aberta = any(
            entrada["consumer"] == consumer and entrada["event_id"] == event_id
            for entrada in self._ligacao.servidor.dlq
        )
        if ja_aberta:
            self.rowcount = 0
        else:
            self._ligacao.servidor.dlq.append(
                {
                    "consumer": consumer,
                    "event_id": event_id,
                    "tipo": parametros[2],
                    "versao": parametros[3],
                    "tenant_id": parametros[4],
                    "envelope": parametros[5],
                    "erro": parametros[6],
                    "tentativas": parametros[7],
                    "ultima_falha": parametros[8],
                    "ultima_falha_classe": parametros[9],
                }
            )
            self.rowcount = 1
        self.description = None
        self._linhas = []

    def _conversa(self, parametros: tuple) -> None:
        tenant_id, contact_id = str(parametros[0]), str(parametros[1])
        candidatas = [
            linha
            for linha in self._ligacao.servidor.conversas
            # **A RLS primeiro, e o predicado depois.** As duas condicoes sao a
            # mesma neste caso e nao sao a mesma coisa: a primeira e o
            # isolamento (`app.tenant_id`) e a segunda e a consulta. Separa-las
            # aqui e o que faz o teste do envelope forjado medir o isolamento.
            if linha.tenant_id == self._ligacao.tenant
            and linha.tenant_id == tenant_id
            and linha.contact_id == contact_id
        ]
        candidatas.sort(key=lambda l: (l.id != parametros[2], -(l.last_inbound_at or -1e18), l.id))
        colunas = [("conversa",), ("modo",), ("handoff_a_espera",), ("resposta_por_entregar",), ("janela_fechada",)]
        if not candidatas:
            self._uma_linha(colunas, [])
            return
        escolhida = candidatas[0]
        self._uma_linha(
            colunas,
            [
                (
                    escolhida.id,
                    escolhida.modo,
                    escolhida.handoff_a_espera,
                    escolhida.resposta_por_entregar,
                    escolhida.janela_fechada,
                )
            ],
        )

    def _ha_mais_nova(self, p: tuple) -> None:
        tenant, desde, conversa, seq, *_, draft, versao = p
        self._uma_linha(
            [("exists",)],
            [(
                any(
                    e["tipo"] == TIPO_DA_INCERTA and e["tenant_id"] == tenant and e["ocorrido_em"] >= desde
                    and e["agregado"]["id"] == conversa and e["agregado"]["seq"] > seq
                    and (e["payload"]["draft_id"], str(e["payload"]["draft_version"])) == (draft, versao)
                    for e in self._ligacao.servidor.arquivo.values()
                ),
            )],
        )

    def _dos_guardados(self, texto: str, p: tuple) -> None:
        """As instrucoes do `guardados.py`, com a RLS por `app.tenant_id`."""
        servidor, ligacao = self._ligacao.servidor, self._ligacao
        ligacao.antes_de_mexer()
        minhas = {k: l for k, l in servidor.guardados.items() if k[0] == ligacao.tenant}
        self.description, self._linhas, self.rowcount = None, [], 0
        if texto == guardados.SQL_GUARDAR.strip():
            chave = (str(p[0]), str(p[1]), str(p[2]))
            assert chave[0] == ligacao.tenant, "a RLS recusava esta linha"
            linha = servidor.guardados.setdefault(
                chave,
                {"tipo": p[3], "order_id": p[4], "contact_id": p[5], "conversation_id": p[6],
                 "supressoes": 0, "ordem": len(servidor.guardados)},
            )
            linha.update(estado=p[7], motivo=p[8], sai_apos=p[9], junto_a=None, nota=False)
        elif texto == guardados.SQL_EMITIR_GUARDADO.strip():
            servidor.emitidos.append(p)
            self._uma_linha([("evt_emitir",)], [("emitido",)])
        elif texto == guardados.SQL_GUARDADOS.strip():
            achadas = sorted(
                (l["ordem"], k[2], l)
                for k, l in minhas.items()
                if (k[1], l["conversation_id"], l["estado"]) == (p[1], p[2], guardados.GUARDADO)
            )
            self._uma_linha(
                [("event_id",)] * 6,
                [
                    (e, l["tipo"], l["order_id"], l["supressoes"], l["nota"],
                     None if l["sai_apos"] is None else math.ceil(l["sai_apos"].timestamp() - servidor.agora))
                    for _, e, l in achadas
                ],
            )
        elif texto == guardados.SQL_MUDAR.strip():
            linha = minhas.get((str(p[2]), str(p[3]), str(p[4])))
            if linha is not None and linha["estado"] != p[5]:
                linha.update(estado=p[0], motivo=p[1])
        elif texto == guardados.SQL_SEM_CONVERSA.strip():
            self.description = None
            if (str(p[4]), str(p[5])) in servidor.contactos and str(p[4]) == ligacao.tenant:
                servidor.guardados[(str(p[4]), str(p[0]), str(p[1]))] = {
                    "tipo": p[2], "order_id": p[3], "contact_id": p[5], "conversation_id": None, "supressoes": 0,
                    "ordem": len(servidor.guardados), "nota": False, "sai_apos": None, "junto_a": None,
                    "estado": guardados.POR_AVISAR, "motivo": guardados.MOTIVO_SEM_CONVERSA,
                }
                self.rowcount = 1
        elif texto == guardados.SQL_JUNTAR.strip():
            linha = minhas.get((str(p[2]), str(p[3]), str(p[4])))
            if linha is not None and linha["estado"] == guardados.GUARDADO:
                linha.update(estado=guardados.ENVIADO, motivo=p[0], junto_a=p[1])
        elif texto == guardados.SQL_ESPERAR.strip():
            for evento in p[3]:
                linha = minhas.get((str(p[1]), str(p[2]), evento))
                if linha is not None and linha["estado"] == guardados.GUARDADO:
                    linha.update(sai_apos=p[0], motivo=guardados.MOTIVO_DE_NOITE)
        elif texto == guardados.SQL_SUBSTITUIR.strip():
            for k, l in minhas.items():
                if (
                    (k[1], l["order_id"]) == (p[1], p[2])
                    and k[2] != p[3]
                    and l["tipo"] not in p[4]
                    and l["estado"] in (guardados.GUARDADO, guardados.POR_AVISAR)
                ):
                    l.update(estado=guardados.CALADO, motivo=guardados.MOTIVO_SUBSTITUIDO)
        elif texto == guardados.SQL_ANOTAR.strip():
            for evento in p[2]:
                linha = minhas.get((str(p[0]), str(p[1]), evento))
                if linha is not None and linha["estado"] == guardados.GUARDADO:
                    linha["nota"] = True
        elif texto == guardados.SQL_SUPRESSOES.strip():
            linha = minhas.get((str(p[0]), str(p[1]), str(p[2])))
            self._uma_linha([("supressoes",)], [] if linha is None else [(linha["supressoes"],)])
        else:
            assert texto == guardados.SQL_MENSAGEM_POR_RESPONDER.strip(), texto
            self._uma_linha([("por_responder",)], [(servidor.mensagem_por_responder,)])

    def _entitlement(self, parametros: tuple) -> None:
        """As quatro colunas do `SQL_ENTITLEMENT`, pela ordem de la.

        O `permitido` **vem da coluna** e nao se recalcula aqui, como o
        `_montar` do KAM-009 exige: a regra dos tres estados do *tenant* vive no
        SQL, e uma segunda copia dela nesta base falsa fazia o teste medir a
        copia.
        """
        tenant_id, modulo = str(parametros[0]), str(parametros[1])
        if self._ligacao.tenant != tenant_id:
            self._uma_linha(
                [("estado_tenant",), ("tem_linha",), ("ativo",), ("permitido",)], []
            )
            return
        permitido = self._ligacao.servidor.entitlements.get((tenant_id, modulo), True)
        self._uma_linha(
            [("estado_tenant",), ("tem_linha",), ("ativo",), ("permitido",)],
            [("ativo", True, permitido, permitido)],
        )

    # ------------------------------------------------------------- DB-API

    def _uma_linha(self, descricao: list[tuple], linhas: list[tuple]) -> None:
        self.description = descricao
        self._linhas = linhas
        self.rowcount = len(linhas)

    def fetchone(self):
        return self._linhas[0] if self._linhas else None

    def fetchall(self):
        return list(self._linhas)

    def close(self) -> None:
        self.fechado = True


class LigacaoFalsa:
    """Uma ligacao DB-API: `cursor`, `commit`, `rollback`, `close`."""

    autocommit = False

    def __init__(self, servidor: Servidor) -> None:
        self.servidor = servidor
        self.tenant: str | None = None
        self.sql: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.fechada = False
        #: As marcas escritas **nesta** transaccao, para o `rollback` as
        #: desfazer. E o minimo de transaccao que o criterio 2 precisa: sem ele,
        #: um efeito que levanta deixava a marca escrita e a re-entrega lia
        #: «duplicado» — o efeito nunca mais acontecia.
        self.marcadas: list[tuple[str, str]] = []
        #: A `held_notices` e os emitidos como estavam antes desta transaccao.
        self._antes: tuple[dict, list] | None = None

    def antes_de_mexer(self) -> None:
        if self._antes is None:
            servidor = self.servidor
            self._antes = ({k: dict(l) for k, l in servidor.guardados.items()}, list(servidor.emitidos))

    def cursor(self) -> CursorFalso:
        return CursorFalso(self)

    def commit(self) -> None:
        self.commits += 1
        self.marcadas = []
        self._antes = None

    def rollback(self) -> None:
        self.rollbacks += 1
        with self.servidor.trinco:
            for chave in self.marcadas:
                self.servidor.consumidos.pop(chave, None)
            if self._antes is not None:
                self.servidor.guardados, self.servidor.emitidos = self._antes
        self._antes = None
        self.marcadas = []

    def close(self) -> None:
        self.fechada = True
        with self.servidor.trinco:
            self.servidor.fechadas += 1


class TrancaFalsa:
    """A `TrancaDeConversas`, com a exclusao e o registo de quem a tomou."""

    def __init__(self) -> None:
        import asyncio
        import contextlib

        self._por_thread: dict[str, asyncio.Lock] = {}
        self.tomadas: list[str] = []
        self.sobrepostas = 0
        self._dentro: set[str] = set()
        self._asyncio = asyncio
        self._contextlib = contextlib

    def tomar(self, thread_id: str):
        trinco = self._por_thread.setdefault(thread_id, self._asyncio.Lock())

        @self._contextlib.asynccontextmanager
        async def _tomar():
            async with trinco:
                if thread_id in self._dentro:
                    self.sobrepostas += 1
                self._dentro.add(thread_id)
                self.tomadas.append(thread_id)
                try:
                    yield
                finally:
                    self._dentro.discard(thread_id)

        return _tomar()


class OutboundEspiao:
    """O Outbound, com memoria do que lhe pediram e do que devolveu."""

    def __init__(self, desfecho: str = "livre") -> None:
        self.desfecho = desfecho
        self.chamadas: list[dict[str, Any]] = []

    def notificar(self, *, tenant_id: str, notificacao, chave: str) -> str:
        self.chamadas.append(
            {"tenant_id": tenant_id, "notificacao": notificacao, "chave": chave}
        )
        return self.desfecho


class HndEspiao:
    """A porta do dono. **Nunca** devia receber nada que seja do caminho do cliente.

    `resposta` e o que a porta devolve; uma excepcao levanta-se (o `Adiar` de juntar avisos).
    """

    def __init__(self, resposta: tuple[str, int] | Exception = ("dono", 1)) -> None:
        self.resposta = resposta
        self.registados: list[tuple[str, str, str]] = []
        self.chamadas: list[dict[str, Any]] = []

    def guardar(self, *, consumidor: str, envelope) -> None:
        self.registados.append((consumidor, envelope.id, envelope.tipo))

    def avisar(self, *, bd: Any, tenant_id: str, tentativa: int) -> tuple[str, int]:
        self.chamadas.append({"tenant_id": tenant_id, "tentativa": tentativa})
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


class NotaEspia:
    """A nota ao colega pelo HND (KAM-475). `erro` e o Chatwoot em baixo."""

    def __init__(self, saiu: bool = True, erro: Exception | None = None) -> None:
        self.saiu, self.erro = saiu, erro
        self.textos: list[str] = []

    def __call__(self, *, tenant_id: str, conversation_id: str, texto: str) -> bool:
        self.textos.append(texto)
        if self.erro is not None:
            raise self.erro
        return self.saiu


class ContactoFixo:
    """Resolve o contacto de qualquer agregado para o mesmo valor."""

    def __init__(self, contact_id: str) -> None:
        self.contact_id = contact_id
        self.pedidos: list[tuple[str, str]] = []
        #: O tenant de cada pedido (KAM-284): o do envelope, nunca o do *payload*.
        self.tenants: list[str] = []

    def contacto_de(self, agregado_tipo: str, agregado_id: str, *, tenant_id: str) -> str:
        self.pedidos.append((agregado_tipo, agregado_id))
        self.tenants.append(tenant_id)
        return self.contact_id


class AgendaDeEnsaio:
    """A agenda atras da `PortaDeMarcacao` (KAM-184), com estado observavel.

    **Guarda marcacoes e nao chamadas**, e e isso que a torna o instrumento do
    criterio 5: o que se mede e o **artefacto** — uma marcacao que estava em
    `hold` e passou a `confirmada` —, e nao «a porta foi chamada». Um duplo que
    so contasse chamadas ficava verde com uma accao que chamasse a agenda e
    ignorasse a resposta.

    Os quatro estados e a transicao sao os da revisao `0025` (`servicos.bookings`,
    dicionario §3.3). O que **nao** e de la e a coluna `order_id`: nenhuma
    superficie liga hoje uma encomenda a uma marcacao — nem a `servicos.bookings`,
    nem a `platform.orders_mirror` da revisao `0030` —, e e precisamente essa a
    rota (b) do criterio 1 do KAM-184, **devolvida ao fundador**. Aqui ela esta
    porque quem implementar a porta tera de a ter de alguma forma; este duplo
    **nao** decide qual.
    """

    def __init__(self) -> None:
        #: `booking_id` -> `{order_id, estado}`. **Sem `inicio_at`**: a porta
        #: devolve um identificador e nao um objecto, e uma coluna que nenhum
        #: ensaio le era a mesma especulacao que a revisao adversarial tirou do
        #: `MarcacaoConfirmada`.
        self.marcacoes: dict[str, dict[str, str]] = {}
        #: Os pedidos que a porta recebeu, por ordem. Para o par negativo: sem
        #: isto nao se distingue «nao confirmou» de «nem chegou a pedir».
        self.pedidos: list[tuple[str, str, str]] = []
        #: Posto a `True`, a porta levanta `MarcacaoPorResolver` — que e o que a
        #: implementacao por omissao faz em producao.
        self.nao_sei = False

    def com_marcacao(
        self, *, booking_id: str, order_id: str, estado: str = "hold"
    ) -> AgendaDeEnsaio:
        """Semeia uma marcacao. Devolve-se para encadear na montagem."""
        self.marcacoes[booking_id] = {"order_id": order_id, "estado": estado}
        return self

    def estado_de(self, booking_id: str) -> str:
        return self.marcacoes[booking_id]["estado"]

    def confirmar_com_sinal(
        self, *, tenant_id: str, order_id: str, event_id: str
    ) -> str | None:
        from kamba_agr.eventos.handlers import MarcacaoPorResolver

        self.pedidos.append((tenant_id, order_id, event_id))
        if self.nao_sei:
            raise MarcacaoPorResolver("agenda_por_ligar")
        for booking_id, marcacao in self.marcacoes.items():
            if marcacao["order_id"] != order_id:
                continue
            if marcacao["estado"] in ("cancelada", "expirada"):
                continue
            # **Idempotente**, como o `confirmBooking` do KAM-047: uma segunda
            # confirmacao da mesma marcacao devolve a que ja existe e nao cria
            # nada. E o que faz a re-entrega de um evento ser inofensiva.
            marcacao["estado"] = "confirmada"
            return booking_id
        # Esta encomenda nao tem marcacao: uma encomenda de produtos num
        # *tenant* que tambem tem Servicos activa. Nao e uma falha.
        return None
