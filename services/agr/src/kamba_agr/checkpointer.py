"""O checkpointer do AGR sobre `pg8000` (KAM-026).

## Porque e que este codigo existe, em vez do `AsyncPostgresSaver`

O `docs/tecnica/02` §12 nomeia o `langgraph-checkpoint-postgres` 3.1.2, e o `E4`
§2.6 da-o como «MIT | SIM, sem restricoes». O pacote e MIT; **o fecho dele nao
e**. Medido contra o PyPI, nao de memoria:

    langgraph-checkpoint-postgres 3.1.2   MIT
      -> psycopg >= 3.2.0                 LGPL-3.0-only
      -> psycopg-pool >= 3.2.0            LGPL-3.0-only

O `ci/licenses.yaml` nega o prefixo `LGPL`, e este repositorio ja recusou o
`psycopg` pelo nome duas vezes por escrito — `db/requirements/migrations.in`
(KAM-003) tem a tabela com a medicao, e o `runtime.in` deste servico repete-a.
Emendar a politica pede dois revisores (DoD do KAM-002), que esta fase nao tem.

O que se usa e o `langgraph-checkpoint` (MIT, fecho de **35** pacotes sem
nenhuma licenca negada — o numero e o das entradas medidas, e nao o de 36 que
uma versao anterior desta nota dizia): dele vem a **interface** — `BaseCheckpointSaver` — e o
**serializador**, que e a parte dificil e a que nao se reescreve. O que fica
nosso e o SQL, em `consultas.py`, sobre o `pg8000` que e o driver de toda a casa.

## Sincrono por dentro, assincrono por fora

O `pg8000` e sincrono e o AGR e assincrono. A travessia e a mesma que o
`conversa.py` do KAM-025 escreveu: `asyncio.to_thread`. Nao se inventa aqui um
segundo padrao para o mesmo problema.

## Vias, e nao uma ligacao so nem um *pool* (KAM-625)

Duas corrotinas a usar a mesma ligacao do `pg8000` ao mesmo tempo corrompem o
protocolo, pelo que cada ligacao tem um `asyncio.Lock`. Com uma so, as gravacoes
de todas as conversas do processo faziam fila: com vinte e quatro clientes ao
mesmo tempo era ela, e nao o modelo, que os fazia esperar.

Sao agora `VIAS`, cada uma com a sua ligacao, e **uma conversa usa sempre a
mesma**, escolhida pelo `thread_id`. Num *pool* em que cada instrucao levasse a
ligacao que estivesse livre, as gravacoes de um turno deixavam de sair por ordem,
e uma queda vista numa ligacao nao recusava o turno que ia a meio noutra
(`TrancaPerdidaError`). Assim, cada conversa ve o que via com uma so.

shortcut: duas conversas podem calhar na mesma via com outra parada; revê-se
quando a medicao em `staging` mostrar espera pela via com as outras livres.

## O que este checkpointer **nao** implementa, e porque

O `BaseCheckpointSaver` levanta `NotImplementedError` no que nao se sobrepoe, e
isso e o comportamento certo: melhor levantar do que devolver um estado errado
em silencio.

- **`aprune` (a poda «ultimos N» do criterio 8).** A propria interface avisa que
  um `keep_latest` ingenuo corta a cadeia de um canal `DeltaChannel` e que o
  valor «would silently reconstruct as empty (no error raised)». Ela nomeia como
  opcao segura «skip pruning threads whose graph uses `DeltaChannel`». Nenhum
  grafo daqui o usa, e a poda faz-se fora deste ficheiro, na volta diaria da
  retencao (`retencao.podar`, KAM-564), como `kamba_batch`.
- **`acopy_thread` (a fusao de contactos).** O `docs/tecnica/02` §12 diz que a
  fusao migra o *thread*, e o §12 do `docs/tecnica/01` repete-o. Nenhum criterio
  deste bloco o pede, e quem funde contactos e o modulo de identidade noutro
  processo. Fica para quem tiver o gancho.
- **`aget_delta_channel_history`.** Depende do `checkpoint_blobs` que esta
  esquema nao tem, pela razao escrita na revisao `0020`.
- **Os metodos sincronos** (`get_tuple`, `put`, ...). O AGR so chama os
  assincronos. Um grafo sincrono levanta, e levanta a dizer o que falta.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import zlib
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, Final

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from . import consultas
from .ligacao import morreu_parada
from .metricas import METRICA_LATENCIA_CHECKPOINT, METRICA_TAMANHO_DO_ESTADO
from .passos_do_turno import Passo, medido
from .tls.erros import Fact
from .trancas import TRANCADO_DESDE

#: Quantas mensagens a janela recortada do estado pode levar, alem do `summary`
#: (`docs/tecnica/02` §12: «ultimas K, K a calibrar»).
#:
#: **20 e *proposta*, nao medicao.** O desenho nao lhe da valor e nao ha
#: conversa real para medir. Vinte sao cerca de dez trocas, que e o que uma
#: compra por WhatsApp leva antes de o `summary` passar a valer mais do que o
#: detalhe. Calibra-se em dois sitios: no *golden* do KAM-040, que mede se a
#: resposta piora com menos, e no `llm_call_log` do KAM-030, que mede o que cada
#: mensagem a mais custa.
JANELA_MAXIMA: Final = 20

#: Quantas ligacoes gravam o estado ao mesmo tempo. *Proposta* (KAM-625). Contam nas `LIGACOES_DO_PROCESSO`.
VIAS: Final = 3

#: A forma do `thread_id` (dicionario §3.1): `{tenant_id}:{contact_id}`.
#:
#: Em minusculas, como o `contexto.py` do KAM-025 — o `UUID` que o PostgreSQL
#: devolve e minusculo, e aceitar as duas formas dava duas *threads* para a
#: mesma conversa.
FORMA_DO_THREAD: Final = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r":[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

#: Os tipos **nossos** que o estado leva (KAM-687). O que aqui nao esteja, e a biblioteca tambem nao
#: conheca, volta do *checkpoint* como um `dict`: a conversa retomada perdia o objecto. Quem puser um
#: tipo novo num campo do `ConversaState` junta-o aqui; o `services/agr/tests/memoria_exigente.py`
#: recusa, na gravacao, o que faltar. **Um tipo daqui nao muda de modulo nem de nome**, porque as
#: conversas gravadas levam os dois.
TIPOS_DO_ESTADO: Final[tuple[type, ...]] = (Fact,)

#: O *namespace* do grafo de topo. O LangGraph passa cadeia vazia quando nao ha
#: subgrafo, e a coluna tem `DEFAULT ''` por isso.
NS_DE_TOPO: Final = ""


class JanelaExcedidaError(RuntimeError):
    """O estado a persistir tem mais mensagens do que a janela admite.

    **O que isto custa se o recorte nao estiver ligado, e vale saber antes:**
    com o KAM-027 feito e o `ingest` do KAM-031 por fazer, a mensagem numero
    `JANELA_MAXIMA + 1` de uma conversa faz **todos** os `aput` dela levantar —
    o turno falha, o *job* volta a fila e repete, e a conversa fica morta sem o
    cliente receber resposta. A alternativa (recortar aqui) era pior de outra
    maneira, e esta escrita abaixo; o que nao se pode e ligar o checkpointer a
    um grafo sem ligar tambem o recorte. Achado da revisao adversarial.

    A guarda conta **mensagens, nao octetos**: uma mensagem muito grande passa,
    e nada limita o tamanho do `bytea`. O `agr_checkpoint_state_bytes` e o
    numero que o diria.

    Levanta em vez de recortar. Recortar aqui era o `checkpointer` a decidir o
    que o grafo guarda: o estado em memoria do grafo passava a divergir do que
    esta na base, e a leitura seguinte devolvia menos mensagens do que a
    execucao escreveu — sem erro nenhum. O recorte e do `ingest` (KAM-031), e
    `estado.recortar_janela` e a funcao que ele chama.
    """


class TrancaPerdidaError(RuntimeError):
    """A base caiu a meio deste turno, e a tranca da conversa caiu com ela (KAM-429).

    O LangGraph grava em segundo plano: a escrita que apanha a queda so levanta
    no fim do `ainvoke`, e ate la as seguintes saiam pela ligacao nova, por cima
    do que outra replica ja estivesse a gravar na mesma conversa. Medido pela
    revisao adversarial: nove instrucoes depois da queda.
    """


class _Via:
    """Uma ligacao, a tranca que a guarda, e quando caiu a ultima."""

    def __init__(self, ligacao: Any | None) -> None:
        self.ligacao = ligacao
        # Um turno trancado antes disto nao toca na base.
        self.caiu_em: float | None = None
        self.tranca = asyncio.Lock()


def serializador() -> JsonPlusSerializer:
    """O serializador do estado, com os nossos tipos registados (KAM-687).

    Sem a lista, a biblioteca le qualquer tipo que esteja gravado e avisa que uma versao futura o
    recusa. Com ela le so os que conhece e os nossos, e uma actualizacao nao muda o que se le.
    """
    return JsonPlusSerializer(allowed_msgpack_modules=TIPOS_DO_ESTADO)


class CheckpointerDoAgr(BaseCheckpointSaver[int]):
    """O `BaseCheckpointSaver` do AGR, com o SQL de `consultas.py`.

    Parametrizado em `int` e nao em `str`: o `get_next_version` da interface tem
    implementacao por omissao com versoes inteiras e **levanta** se a versao for
    uma cadeia. Em inteiros nao se sobrepoe nada.
    """

    def __init__(
        self,
        ligacao: Any,
        *,
        abrir_ligacao: Callable[[], Any] | None = None,
        vias: int = 1,
        serde: Any = None,
        metricas: Any = None,
    ) -> None:
        """`ligacao` e a do arranque; `abrir_ligacao` abre as que se seguem.

        A primeira entra ja aberta porque e ela a guarda do arranque (KAM-026,
        criterio 3). A segunda e o que deixa o processo voltar de um reinicio do
        PostgreSQL (KAM-429): sem ela, uma ligacao morta fica, e quem a passou e
        que responde por ela — e o caso das baterias, que fecham a sua.

        As outras `vias` abrem-se no primeiro turno que as usar.
        """
        super().__init__(serde=serde or serializador())
        if vias < 1 or (vias > 1 and abrir_ligacao is None):
            raise ValueError("mais de uma via pede um `abrir_ligacao`")
        self._abrir = abrir_ligacao
        self._vias = [_Via(ligacao if n == 0 else None) for n in range(vias)]
        # Opcional como o `#log` do `coexistencia.ts`: as baterias que nao
        # medem metricas nao tem de montar um duplo para as ignorar.
        self._metricas = metricas

    # -- leitura ------------------------------------------------------------

    @medido(Passo.LER_O_ESTADO)
    async def aget_tuple(self, config: Any) -> CheckpointTuple | None:
        thread_id, ns, checkpoint_id = _coordenadas(config)
        if checkpoint_id is None:
            linhas = await self._correr(
                thread_id, consultas.SQL_CHECKPOINT_RECENTE, (thread_id, ns)
            )
        else:
            linhas = await self._correr(
                thread_id, consultas.SQL_CHECKPOINT_POR_ID, (thread_id, ns, checkpoint_id)
            )
        if not linhas:
            return None
        return await self._montar(thread_id, ns, linhas[0])

    async def alist(
        self,
        config: Any | None,
        *,
        filter: dict[str, Any] | None = None,
        before: Any | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        # **Um filtro de metadados levanta, nao se ignora.** Os metadados estao
        # serializados numa coluna `bytea` e nao em `jsonb`, pelo que nao ha
        # como filtrar por eles em SQL. Ignorar o argumento devolvia o historico
        # inteiro a quem pediu um pedaco — a resposta errada sem erro, que e
        # pior do que a excepcao.
        if filter:
            raise NotImplementedError(
                "alist com filtro de metadados: os metadados estao em bytea, "
                "nao em jsonb"
            )
        if config is None:
            # O contrato admite `config=None` para listar **todas** as
            # *threads*. Nao se implementa — e levanta a dizer isso, em vez de
            # se disfarcar de erro de argumento no `_coordenadas`.
            raise NotImplementedError("alist sem config: listar todas as threads")
        thread_id, ns, _ = _coordenadas(config)
        # O `before` da biblioteca pode trazer so o `checkpoint_id`; o
        # `_coordenadas` exige `thread_id` e levantava num `before` legitimo.
        antes = ((before or {}).get("configurable") or {}).get("checkpoint_id")
        linhas = await self._correr(
            thread_id,
            consultas.SQL_LISTAR_CHECKPOINTS,
            # **`limit=None` e `LIMIT NULL`, que em Postgres e «sem limite»** —
            # e o que o contrato diz («Maximum number of checkpoints»). A
            # primeira versao cortava em 100 em silencio, e um historico longo
            # vinha truncado sem ninguem saber.
            (thread_id, ns, antes, antes, limit),
        )
        for linha in linhas:
            yield await self._montar(thread_id, ns, linha)

    # -- escrita ------------------------------------------------------------

    @medido(Passo.GRAVAR_O_ESTADO)
    async def aput(
        self,
        config: Any,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> Any:
        thread_id, ns, pai = _coordenadas(config)
        _exigir_janela(checkpoint)
        comecou = time.monotonic()
        tipo, octetos = self.serde.dumps_typed(checkpoint)
        tipo_meta, octetos_meta = self.serde.dumps_typed(metadata)
        await self._correr(
            thread_id,
            consultas.SQL_GRAVAR_CHECKPOINT,
            (
                thread_id,
                ns,
                checkpoint["id"],
                pai,
                tipo,
                octetos,
                tipo_meta,
                octetos_meta,
            ),
        )
        # **Depois da escrita, e nao antes:** o que se mede e a gravacao
        # inteira, serializar mais escrever.
        #
        # **E nao verifica o alvo do `docs/tecnica/02` §15.1.** Aquilo sao
        # 0,05-0,15 s de latencia tipica, e isto e um *gauge* do **ultimo**
        # valor — a mesma limitacao que o `agr_turn_latency_ms` ja declara, e
        # pela mesma razao (esta biblioteca nao implementa histogramas,
        # ADR-018). Serve para ver que a gravacao nao parou e para apanhar uma
        # ordem de grandeza errada; um percentil mede-se na *suite* e no
        # *staging*, com os valores todos.
        #
        # Sem etiqueta: um `tenant_id` e um UUID com hifenes e o `OBS-I` nao o
        # deixa entrar numa metrica.
        if self._metricas is not None:
            self._metricas.medir(
                METRICA_LATENCIA_CHECKPOINT, (time.monotonic() - comecou) * 1000
            )
            self._metricas.medir(METRICA_TAMANHO_DO_ESTADO, len(octetos))
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    @medido(Passo.GRAVAR_O_ESTADO)
    async def aput_writes(
        self,
        config: Any,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id, ns, checkpoint_id = _coordenadas(config)
        if checkpoint_id is None:
            raise ValueError("aput_writes sem checkpoint_id no config")
        # **As escritas de uma tarefa vao numa transaccao so.** Uma confirmacao
        # por linha deixava, num `SIGKILL` a meio do ciclo, a tarefa com metade
        # das escritas gravadas — e na retoma o LangGraph ve `pending_writes`
        # para aquele `task_id`, da a tarefa por concluida, e a outra metade
        # **perde-se em silencio**. Achado da revisao adversarial.
        instrucoes = []
        for idx, (channel, valor) in enumerate(writes):
            tipo, octetos = self.serde.dumps_typed(valor)
            instrucoes.append(
                (
                    consultas.SQL_GRAVAR_ESCRITA,
                    (
                        thread_id,
                        ns,
                        checkpoint_id,
                        task_id,
                        task_path,
                        idx,
                        channel,
                        tipo,
                        octetos,
                    ),
                )
            )
        if instrucoes:
            await self._correr_todas(thread_id, instrucoes)

    def _via(self, thread_id: str) -> _Via:
        return self._vias[zlib.crc32(thread_id.encode()) % len(self._vias)]

    async def renovar(self, thread_id: str) -> None:
        """Deixa a ligacao desta conversa viva e aberta. Antes de cada tranca (KAM-429).

        E o unico sitio onde a troca nao custa um turno: quem vai tomar a tranca
        ainda nao gravou nada. **Os turnos que ja iam a meio ficam recusados**,
        pela razao do `_desfazer`, e e por isso que a hora da queda se escreve.

        **Abre ja, e nao na primeira escrita**: aberta com a tranca tomada, nao
        havia ligacao que mostrasse uma segunda queda pelo meio, e o turno gravava
        sem tranca. Achado da revisao adversarial.
        """
        if self._abrir is not None:
            await self._na_thread(self._via(thread_id), self._renovar_sincrono)

    def _renovar_sincrono(self, via: _Via) -> None:
        assert self._abrir is not None
        if via.ligacao is not None and morreu_parada(via.ligacao):
            self._desfazer(via, via.ligacao)
        if via.ligacao is None:
            via.ligacao = self._abrir()

    def fechar(self) -> None:
        """Larga as ligacoes. Corre no `lifespan`, como o `trancas.fechar`.

        Tem chamador de proposito: o `TrancaDeConversas.fechar` do KAM-025
        existiu sem um e foi achado critico da revisao adversarial. Uma tomada
        que nao fecha fica no servidor ate ele notar, e as que o AGR abre sao
        poucas e longas.
        """
        for via in self._vias:
            if via.ligacao is not None:
                # Uma que ja morreu nao deixa as outras abertas.
                with contextlib.suppress(Exception):
                    via.ligacao.close()

    async def adelete_thread(self, thread_id: str) -> None:
        # **Numa transaccao, e os checkpoints primeiro.** A primeira versao
        # apagava as escritas primeiro, a argumentar que a ordem inversa
        # deixava escritas orfas — e deixa, mas uma escrita orfa **nunca e
        # lida**: todas as leituras partem da tabela `checkpoints`. O que a
        # ordem antiga deixava numa falha a meio era pior nas duas contas que
        # importam: uma *thread* viva e legivel **sem** as suas escritas
        # pendentes (o grafo re-executa tarefas ja concluidas), e, para o
        # apagamento a pedido do titular (KAM-070), o texto do cliente a ficar
        # exactamente onde ele esta — no `lg.checkpoints.checkpoint`. Numa
        # transaccao so, a questao da ordem deixa de se por. Achado da revisao
        # adversarial.
        await self._correr_todas(
            thread_id,
            [
                (consultas.SQL_APAGAR_CHECKPOINTS_DA_THREAD, (thread_id,)),
                (consultas.SQL_APAGAR_ESCRITAS_DA_THREAD, (thread_id,)),
            ],
        )

    # -- base ---------------------------------------------------------------

    async def _correr(
        self, thread_id: str, sql: str, parametros: tuple[Any, ...]
    ) -> list[list[Any]]:
        return await self._correr_todas(thread_id, [(sql, parametros)])

    async def _correr_todas(
        self, thread_id: str, instrucoes: Sequence[tuple[str, tuple[Any, ...]]]
    ) -> list[list[Any]]:
        """Corre as instrucoes **numa transaccao so** e devolve a ultima leitura."""
        return await self._na_thread(self._via(thread_id), self._correr_sincrono, instrucoes)

    async def _na_thread(self, via: _Via, funcao: Callable[..., Any], *argumentos: Any) -> Any:
        """Uma *thread* de cada vez em cada ligacao.

        **A tranca nao se larga com a *thread* a meio.** O `asyncio.to_thread`
        nao cancela a *thread*: um `CancelledError` no `await` desenrolava o
        `async with`, libertava o `asyncio.Lock` e deixava a *thread* a meio do
        protocolo do `pg8000` na mesma tomada — e a corrotina seguinte entrava
        e usava-a em paralelo, que e a corrupcao que a tranca existe para
        evitar. O cancelamento e caminho vivo (`turno.py` trata-o em dois
        sitios). Achado da revisao adversarial.
        """
        async with via.tranca:
            tarefa = asyncio.ensure_future(
                asyncio.to_thread(funcao, via, *argumentos)
            )
            try:
                return await asyncio.shield(tarefa)
            except asyncio.CancelledError:
                # Espera a *thread* acabar antes de largar a tranca. Sem isto o
                # `shield` so adia o problema: o `await` levanta na mesma e o
                # `async with` sai com a tomada ocupada.
                await asyncio.wait([tarefa])
                raise

    def _correr_sincrono(
        self, via: _Via, instrucoes: Sequence[tuple[str, tuple[Any, ...]]]
    ) -> list[list[Any]]:
        desde = TRANCADO_DESDE.get()
        if desde is not None and via.caiu_em is not None and desde <= via.caiu_em:
            raise TrancaPerdidaError("tranca_perdida")
        if via.ligacao is None:
            # Com a tranca tomada nunca se abre: quem abre e o `renovar`, antes.
            if desde is not None:
                raise TrancaPerdidaError("sem_ligacao")
            # A anterior caiu e foi largada. Se o servidor ainda nao voltou,
            # isto levanta, o turno falha como falharia, e o seguinte tenta.
            assert self._abrir is not None
            via.ligacao = self._abrir()
        ligacao = via.ligacao
        linhas: list[list[Any]] = []
        try:
            for sql, parametros in instrucoes:
                cursor = ligacao.cursor()
                try:
                    cursor.execute(sql, parametros)
                    # O `pg8000` levanta em `fetchall()` numa instrucao sem
                    # resultado, e um `DELETE` nao tem. O `description` e
                    # `None` nessas.
                    linhas = list(cursor.fetchall()) if cursor.description else []
                finally:
                    cursor.close()
            ligacao.commit()
        except BaseException:
            # **Desfaz, e isto nao e cerimonia.** A ligacao e `autocommit=False`
            # e o `pg8000` abre transaccao antes de cada instrucao sem a desfazer
            # no erro. Sem este `rollback`, um `statement_timeout` deixava a
            # ligacao desta via em `25P02 current transaction is
            # aborted` **para sempre**: todas as instrucoes seguintes falhavam,
            # nenhuma chegava ao `commit`, e o checkpointer ficava morto para
            # todas as conversas dela sem que nada o dissesse. Achado da revisao
            # adversarial.
            self._desfazer(via, ligacao)
            raise
        return linhas

    def _desfazer(self, via: _Via, ligacao: Any) -> None:
        """Desfaz a transaccao e, sabendo abrir outra, larga a ligacao (KAM-429).

        **O `rollback` nao chega quando a tomada caiu**, e nao serve para o
        descobrir: o do `pg8000` volta calado se nao houver transaccao aberta,
        que e o estado de uma ligacao parada quando o servidor reinicia. Larga-se
        por isso em qualquer falha, como o `trancas.py`: abrir uma ligacao a mais
        depois de um erro raro custa menos do que adivinhar qual deles a matou.

        **E nao se repete a instrucao aqui.** Um reinicio do servidor larga
        tambem a tranca da conversa, e outra replica pode ja estar a correr o
        turno seguinte: escrever pela ligacao nova era gravar por cima dela. Pela
        mesma razao, os turnos que ja iam a meio ficam recusados ate ao fim
        (`TrancaPerdidaError`). O turno falha, o *job* volta a fila, e recomeca com
        a tranca tomada.
        """
        try:
            ligacao.rollback()
        except Exception:  # noqa: BLE001 — a ligacao pode ja estar morta
            # Nao se esconde o erro original por causa do `rollback`: se a
            # tomada caiu, e a excepcao de cima que diz o que aconteceu.
            pass
        if self._abrir is None:
            return
        via.caiu_em = time.monotonic()
        via.ligacao = None
        try:
            ligacao.close()
        except Exception:  # noqa: BLE001 — ja esta quebrada
            pass

    async def _montar(
        self, thread_id: str, ns: str, linha: Sequence[Any]
    ) -> CheckpointTuple:
        checkpoint_id, pai, tipo, octetos, tipo_meta, octetos_meta = linha
        escritas = await self._correr(
            thread_id, consultas.SQL_ESCRITAS_PENDENTES, (thread_id, ns, checkpoint_id)
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint=self.serde.loads_typed((tipo, bytes(octetos))),
            metadata=self.serde.loads_typed((tipo_meta, bytes(octetos_meta))),
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": ns,
                        "checkpoint_id": pai,
                    }
                }
                if pai is not None
                else None
            ),
            pending_writes=[
                (task_id, channel, self.serde.loads_typed((t, bytes(b))))
                for task_id, channel, t, b in escritas
            ],
        )


def _coordenadas(config: Any) -> tuple[str, str, str | None]:
    """O `(thread_id, checkpoint_ns, checkpoint_id)` de um `RunnableConfig`.

    Um `config` sem `thread_id` levanta: e o que o proprio
    `BaseCheckpointSaver` diz na docstring — «Without it, the checkpointer
    cannot save state» —, e um checkpointer que aceitasse a ausencia gravava o
    estado de uma conversa debaixo do de outra.
    """
    configuravel = (config or {}).get("configurable") or {}
    thread_id = configuravel.get("thread_id")
    if not isinstance(thread_id, str) or not thread_id:
        raise ValueError("config sem `thread_id`")
    # **A forma confere-se aqui tambem, e nao so a entrada.** A revisao `0020`
    # declinou o `CHECK` na coluna dizendo que o `contexto.py` a impoe — e
    # impoe, mas so para quem entra por ali. O `compile(checkpointer=...)` do
    # KAM-027 e o `ingest` do KAM-031 constroem o `config` eles proprios, e sem
    # esta linha um `thread_id` de outra origem passava as tres pernas do
    # isolamento sem erro nenhum. Achado da revisao adversarial.
    if not FORMA_DO_THREAD.match(thread_id):
        raise ValueError("thread_id fora de `<uuid>:<uuid>`")
    ns = configuravel.get("checkpoint_ns") or NS_DE_TOPO
    checkpoint_id = configuravel.get("checkpoint_id")
    return thread_id, ns, checkpoint_id


def _exigir_janela(checkpoint: Checkpoint) -> None:
    mensagens = (checkpoint.get("channel_values") or {}).get("messages")
    if isinstance(mensagens, list) and len(mensagens) > JANELA_MAXIMA:
        raise JanelaExcedidaError(
            f"{len(mensagens)} mensagens, janela de {JANELA_MAXIMA}"
        )
