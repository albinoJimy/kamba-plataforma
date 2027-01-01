"""As ligacoes do AGR a base da plataforma (KAM-025, KAM-026, KAM-028 a KAM-034).

O AGR corre com **dois** papeis e abre **seis** ligacoes. Cinco sao do
`kamba_app` (`NOBYPASSRLS`, sem DDL) e nao sao cinco papeis: sao cinco usos que
nao podem partilhar uma tomada, porque o `kamba_core.tenant_guard` recusa uma
segunda transaccao na mesma ligacao. A sexta e de outro papel, e isso **e**
deliberado — ver `PAPEL_DO_CHECKPOINTER` mais abaixo.

| Ligacao | Papel | `autocommit` | Para que serve |
|---|---|---|---|
| leitura | `kamba_app` | nao | `conversations.mode` e `handoffs.status`, dentro de `tenant_guard.tx` |
| tranca | `kamba_app` | **sim** | so `pg_advisory_lock` / `pg_advisory_unlock` (`trancas.py`) |
| tools | `kamba_app` | nao | a ToolLayer: entitlement, backend `plataforma` e `tool_audit` (`tls/`) |
| llm | `kamba_app` | nao | so `dat.llm_call_log` (`llm/registo.py`) |
| handoff | `kamba_app` | nao | o CAS da retoma em `platform.handoffs` (`handoff/retoma.py`) |
| checkpoint | `kamba_agr` | nao | o esquema `lg`, e **nada** do `platform` (`checkpointer.py`) |

A varredura dos prazos do *handoff* **nao** esta na tabela, e nao e
esquecimento: ela atravessa *tenants*, corre como `kamba_batch`, e recebe a
ligacao de quem a chama — como o `retencao.varrer` do KAM-026. Nenhuma funcao
deste modulo abre uma ligacao de lote, para que o processo do AGR nao ganhe um
terceiro papel por causa de um trabalho que corre fora de qualquer pedido.

A das tools e uma tomada propria e nao a da leitura, e a razao e o
`kamba_core.tenant_guard`: ele **recusa** uma segunda transaccao na mesma
ligacao (`LigacaoEmUso`), e uma invocacao de tool abre tres em serie — o
entitlement, o backend e a auditoria. Partilhada com a leitura da palavra da
conversa, a primeira tool de um turno rebentava por uma razao que nao tem nada
a ver com ela.

A da tranca e `autocommit` porque a tranca e de **sessao** e nao de transaccao
(`docs/adr/ADR-L004-fila-e-tranca-do-agr.md`, Decisao 2): com `autocommit` cada
`SELECT` e a sua propria transaccao, a tranca sobrevive-lhe, e nao fica nada
aberto durante os segundos do turno. A de leitura **nao** pode ser `autocommit`,
e o `kamba_core.tenant_guard.tx` recusa-a se for — o `set_config(..., true)`
expirava antes da consulta seguinte, e a RLS devolvia zero linhas.

## Isto le as variaveis do `db/ligacao.py`; nao as define outra vez

Os nomes — `KAMBA_DB_HOST`, `KAMBA_DB_PORT`, `KAMBA_DB_NAME`, e as
palavras-passe em `KAMBA_SECRET_DB_APP_PASSWORD` e
`KAMBA_SECRET_DB_AGR_PASSWORD` — sao os de `db/ligacao.py` (KAM-003, KAM-026), e
os papeis sao os do dicionario §3.2. **Nao se inventa nome nenhum aqui**, e e
deliberado: um segundo conjunto de nomes para a mesma base era o defeito que o
§3.13 ja pagou a inventar `KAMBA_CHR_*_DB_URL`.

A regra nao e «nenhuma variavel nova» — e «nenhum nome que o `db/ligacao.py`
nao tenha». E por isso que o `test_nao_ha_variavel_nova_para_o_agr` compara o
conjunto com o `VARIAVEL_DA_SENHA` **dele** em vez de contar variaveis: um papel
novo passa, um nome inventado nao.

Porque e que ha codigo aqui, entao: o `db/ligacao.py` vive em `db/`, que nao e
um pacote instalado e nao esta no caminho de importacao de um servico. O que
impede as duas copias de divergirem e uma maquina, e nao uma intencao: o
`TestParidadeComODbLigacao` de `tests/test_ligacao.py` carrega o `db/ligacao.py`
pelo caminho e compara os nomes das variaveis e o nome do papel. E a mesma
resposta que o `ten/consultas.py` deu ao mesmo problema entre Python e
TypeScript.

## As ligacoes curtas, reaproveitadas (KAM-617)

A leitura, o llm, os eventos, as mensagens, as accoes, a saida e o estado da venda abriam uma ligacao por uso e
fechavam-na: doze por mensagem, 623 ms de mediana em `staging`. Sao do mesmo papel e quase todas so `tenant_guard.tx`
(o envio de um orcamento segura tambem uma tranca de sessao, e larga-a antes do `close()`), por isso
o `close()` de uma guarda-a para a seguinte (`_Emprestada`). **Nada passa de um uso para o outro**: o `app.tenant_id` e
`SET LOCAL` e morre com a transaccao, e uma ligacao so tem um dono de cada vez. A que falhou, a que ficou com uma
transaccao aberta e a que caiu fecham-se mesmo. A tranca, as tools, o handoff, o concierge e o checkpoint nao entram:
guardam a sua, correm fora do turno ou sao de outro papel.

## O `application_name`, que parece enfeite e nao e

As ligacoes identificam-se em `pg_stat_activity` (`kamba-agr:curta` e
`kamba-agr:tranca`, por exemplo). E o que torna diagnosticavel o unico modo de falha serio
desta escolha: uma tranca presa aparece como uma sessao `kamba-agr:tranca` com
um `pg_locks` de tipo `advisory`, e sem o nome nao se distinguia das outras.

Nenhuma destas funcoes **imprime** a palavra-passe nem a devolve: a mensagem de
uma variavel em falta nomeia a variavel e nunca o valor, como em `db/ligacao.py`.
"""

from __future__ import annotations

import contextlib
import os
import select
import socket
import threading
import weakref
from collections.abc import Callable
from typing import Any, Final

from .passos_do_turno import Passo, medido

#: O papel com que o AGR corre. Dicionario §3.2.
PAPEL: Final = "kamba_app"

#: As variaveis que dizem onde esta a base. As de `db/ligacao.py`.
VAR_HOST: Final = "KAMBA_DB_HOST"
VAR_PORTA: Final = "KAMBA_DB_PORT"
VAR_BASE: Final = "KAMBA_DB_NAME"

#: A palavra-passe do `kamba_app`, no nome que o `EnvProvider` do KAM-010 le
#: (`KAMBA_SECRET_` + o `id` do inventario em maiusculas).
VAR_SENHA: Final = "KAMBA_SECRET_DB_APP_PASSWORD"

#: O papel do checkpointer, e **o segundo papel do AGR** (KAM-026). Dicionario
#: §3.2; criado pelo `db/bootstrap.py` como os outros seis.
#:
#: Sao dois papeis e nao um porque fazem coisas incompativeis. O `kamba_app` le
#: o `platform` e nao toca no `lg`; o `kamba_agr` escreve o `lg` e **nao tem
#: `USAGE` no `platform`** — e isso que o criterio 4 do KAM-026 pede, e e o que
#: faz do estado das conversas um compartimento: o codigo do checkpointer nao
#: tem por onde chegar aos `contacts`, haja o defeito que houver.
#:
#: Isto revoga em parte a nota do modulo acima, que foi escrita no KAM-025 e
#: dizia «nao se acrescenta variavel nenhuma para o AGR». O que ela recusava —
#: e bem — era um **segundo conjunto de nomes para a mesma coisa**
#: (`KAMBA_AGR_DB_URL` a duplicar o `KAMBA_DB_*`). Isto nao e isso: e a
#: palavra-passe de um papel novo, no mesmo esquema de nomes do
#: `db/ligacao.py`, que e quem continua a mandar nos nomes.
PAPEL_DO_CHECKPOINTER: Final = "kamba_agr"
VAR_SENHA_AGR: Final = "KAMBA_SECRET_DB_AGR_PASSWORD"

#: `application_name` de cada uso, para o `pg_stat_activity`.
#: A de todas as ligacoes curtas do `kamba_app` (KAM-617): a mesma serve a leitura, o llm e a saida.
NOME_DAS_CURTAS: Final = "kamba-agr:curta"
NOME_DA_TRANCA: Final = "kamba-agr:tranca"
NOME_DO_CHECKPOINTER: Final = "kamba-agr:checkpoint"
#: A quarta ligacao, da ToolLayer (KAM-028).
NOME_DAS_TOOLS: Final = "kamba-agr:tools"
#: A sexta, da retoma do *handoff* (KAM-034): so `platform.handoffs`.
NOME_DO_HANDOFF: Final = "kamba-agr:handoff"
#: A oitava, do modo concierge (KAM-114): so `platform.draft_decisions`.
NOME_DO_CONCIERGE: Final = "kamba-agr:concierge"


#: Quantas ligacoes a base este processo abre ao mesmo tempo, *proposta* (KAM-494). Dezasseis podem ficar guardadas
#: entre turnos (seis de um uso so, as `VIAS` do checkpoint, as `KAMBA_TLS_LIGACOES` das tools e as `CURTAS_GUARDADAS`); as outras vivem um uso. Sem este
#: numero o tecto era o das *threads*, que muda com a maquina. Entra na conta do `infra/ligacoes.yaml`.
LIGACOES_DO_PROCESSO: Final = 20
#: Quanto se espera por uma vaga antes de falhar como falha uma base cheia, *proposta*. Com fim, porque quem espera
#: pode ter outra ligacao na mao.
ESPERA_POR_VAGA_S: Final = 5.0
_VAGAS = threading.BoundedSemaphore(LIGACOES_DO_PROCESSO)


class SemVagaDeLigacao(RuntimeError):
    """O processo ja tem todas as ligacoes que pode ter. Passageira, como a base cheia."""


class ConfiguracaoEmFalta(RuntimeError):
    """Falta uma variavel de ambiente. A mensagem diz qual; nunca um valor."""


def _exigir(nome: str, ambiente: Any) -> str:
    valor = ambiente.get(nome, "")
    if not valor:
        raise ConfiguracaoEmFalta(
            f"a variavel de ambiente {nome} nao esta definida (ou esta vazia)"
        )
    return valor


@medido(Passo.LIGAR_A_BASE)
def _ligar(
    ambiente: Any,
    autocommit: bool,
    nome: str,
    papel: str = PAPEL,
    var_senha: str = VAR_SENHA,
) -> Any:
    import pg8000.dbapi

    ambiente = os.environ if ambiente is None else ambiente
    porta = ambiente.get(VAR_PORTA, "5432")
    if not porta.isdigit():
        raise ConfiguracaoEmFalta(f"{VAR_PORTA} tem de ser um numero de porta")
    senha, base = _exigir(var_senha, ambiente), _exigir(VAR_BASE, ambiente)
    livre = _VAGAS.acquire(blocking=False)
    if not livre:
        # Uma guardada para depois nao tira o lugar a quem precisa de um agora.
        _fechar(_tirar_guardada())
        livre = _VAGAS.acquire(timeout=ESPERA_POR_VAGA_S)
    if not livre:
        raise SemVagaDeLigacao(
            f"o processo tem {LIGACOES_DO_PROCESSO} ligacoes a base abertas, e nenhuma "
            f"se fechou em {ESPERA_POR_VAGA_S:g} s"
        )
    try:
        ligacao = pg8000.dbapi.connect(
            user=papel,
            password=senha,
            host=ambiente.get(VAR_HOST, "127.0.0.1"),
            port=int(porta),
            database=base,
            application_name=nome,
        )
    except BaseException:
        _VAGAS.release()
        raise
    _devolver_a_vaga_ao_fechar(ligacao)
    ligacao.autocommit = autocommit
    return ligacao


def _devolver_a_vaga_ao_fechar(ligacao: Any) -> None:
    """A vaga volta no `close()`, ou quando a ligacao se perde sem ele: o `aproveitar` larga assim as mortas."""
    devolver = weakref.finalize(ligacao, _VAGAS.release)  # corre uma vez so, por mais que se chame
    devolver.atexit = False
    # Fraca, para a ligacao nao se segurar a si propria: com um ciclo, so o colector a largava.
    a_ligacao = weakref.ref(ligacao)

    def close() -> None:
        viva = a_ligacao()
        try:
            type(viva).close(viva)
        finally:
            devolver()

    ligacao.close = close


def morreu_parada(ligacao: Any) -> bool:
    """A ligacao caiu enquanto ninguem a usava? Sem ida a base (KAM-429).

    Um servidor que reinicia despede-se de cada ligacao e fecha a tomada. Numa
    ligacao parada nao ha nada por ler; se ha, e essa despedida. Quem nao tem uma
    tomada a serio (os duplos das baterias) conta como viva.

    shortcut: le `_usock`, que e privado do `pg8000`, e nao ve uma queda em que o
    servidor desaparece sem fechar a tomada; revê-se ao subir o `pg8000` (ha
    ensaio com o driver a serio na `tests_agr`) ou se essa queda aparecer.
    """
    tomada = getattr(ligacao, "_usock", ligacao)
    if tomada is None:
        return True  # o `close()` do `pg8000` deixa-a assim
    if not isinstance(tomada, socket.socket):
        return False
    if tomada.fileno() < 0:
        return True  # ja fechada deste lado
    # `poll`, e nao `selectors`: esse gasta um descritor, e sem nenhum livre dava
    # por morta uma ligacao viva. Fechar a da tranca larga as trancas do processo.
    sonda = select.poll()
    sonda.register(tomada, select.POLLIN)
    return bool(sonda.poll(0))


def aproveitar(ligacao: Any | None, abrir: Callable[[], Any]) -> Any:
    """A ligacao guardada, ou uma nova se nao ha ou se morreu parada (KAM-429).

    O AGR guarda uma ligacao por uso, e cada uma so descobria que tinha morrido ao
    falhar: depois de um reinicio do PostgreSQL, um turno falhava **uma vez por
    ligacao**. Medido em `staging` a 2026-12-23: quatro tentativas falhadas, e o cliente
    quase tres minutos a espera.

    Chama-se **antes** da primeira instrucao, e nunca a meio de uma transaccao.
    Se `abrir` levantar, quem guarda fica com a fechada, e a vez seguinte troca-a.
    """
    if ligacao is not None and morreu_parada(ligacao):
        try:
            ligacao.close()
        except Exception:  # noqa: BLE001 — ja esta quebrada
            pass
        ligacao = None
    return abrir() if ligacao is None else ligacao


#: Quantas curtas ficam abertas a espera do uso seguinte, *proposta* (KAM-617). Um turno usa quase sempre uma de cada
#: vez; as outras servem os turnos ao mesmo tempo. Contam nas `LIGACOES_DO_PROCESSO`, que nao mudam.
CURTAS_GUARDADAS: Final = 3
_GUARDADAS: list[Any] = []
_TRINCO_DAS_GUARDADAS = threading.Lock()


def _tirar_guardada() -> Any | None:
    with _TRINCO_DAS_GUARDADAS:
        return _GUARDADAS.pop() if _GUARDADAS else None


def _guardar(ligacao: Any) -> bool:
    with _TRINCO_DAS_GUARDADAS:
        if len(_GUARDADAS) >= CURTAS_GUARDADAS:
            return False
        _GUARDADAS.append(ligacao)
        return True


def _fechar(ligacao: Any | None) -> None:
    if ligacao is not None:
        with contextlib.suppress(Exception):  # o uso dela ja acabou, e a vaga volta na mesma
            ligacao.close()


class _Emprestada:
    """Uma ligacao curta na mao de um so dono. O `close()` guarda-a, e este objecto deixa de servir.

    Um objecto por emprestimo, e nao a propria ligacao: um segundo `close()`, ou um uso depois dele, caia numa
    ligacao que ja podia ser de outro turno.
    """

    def __init__(self, ligacao: Any) -> None:
        self._ligacao: Any | None = ligacao
        self._falhou = False

    def __getattr__(self, nome: str) -> Any:
        ligacao = self.__dict__.get("_ligacao")
        if ligacao is None:
            if nome == "_usock":
                return None  # como o `close()` do `pg8000`: o `morreu_parada` le isto
            raise LigacaoDevolvida("esta ligacao ja foi devolvida")
        return getattr(ligacao, nome)

    def rollback(self) -> None:
        """O `tenant_guard.tx` so desfaz quando algo falhou, e o fio pode ter ficado a meio: nao se guarda."""
        self._falhou = True
        self.__getattr__("rollback")()

    def close(self) -> None:
        with _TRINCO_DAS_GUARDADAS:
            ligacao, self._ligacao = self._ligacao, None
        if ligacao is None:
            return
        # Sem saber se ha uma transaccao aberta, ha.
        limpa = not self._falhou and not getattr(ligacao, "_in_transaction", True)
        if not (limpa and not morreu_parada(ligacao) and _guardar(ligacao)):
            _fechar(ligacao)


class LigacaoDevolvida(RuntimeError):
    """Usou-se uma ligacao curta depois do `close()` dela."""


def _curta(ambiente: Any) -> Any:
    """Uma guardada, ou uma nova. Com um `ambiente` dado, sempre uma nova: as guardadas sao as do processo."""
    if ambiente is not None:
        return _ligar(ambiente, autocommit=False, nome=NOME_DAS_CURTAS)
    while (guardada := _tirar_guardada()) is not None:
        if not morreu_parada(guardada):
            return _Emprestada(guardada)
        _fechar(guardada)
    return _Emprestada(_ligar(None, autocommit=False, nome=NOME_DAS_CURTAS))


def ligar_para_leitura(ambiente: Any = None) -> Any:
    """Ligacao transaccional, para usar **sempre** dentro de `tenant_guard.tx`."""
    return _curta(ambiente)


def ligar_para_tranca(ambiente: Any = None) -> Any:
    """A ligacao dedicada da tranca. `autocommit`, e so para `pg_advisory_*`.

    **Nao pode apontar para um *pooler* em modo transaccao.** Em modo
    transaccao a ligacao e devolvida ao *pool* entre instrucoes, e a tranca de
    sessao fica invisivel a quem a tomou e presa para quem vier a seguir — o
    unico modo de falha desta escolha que nao da erro nenhum (ADR-L004,
    Decisao 2). O `KAMBA_DB_HOST` do AGR aponta para a base.
    """
    return _ligar(ambiente, autocommit=True, nome=NOME_DA_TRANCA)


def ligar_para_tools(ambiente: Any = None) -> Any:
    """A ligacao da ToolLayer (KAM-028). Transaccional, papel `kamba_app`.

    `autocommit` **nao**, pela razao da leitura: tudo o que a camada faz na base
    corre dentro de `tenant_guard.tx`, que precisa de o `SET LOCAL
    app.tenant_id` sobreviver ate a consulta seguinte.

    Papel `kamba_app` e nao `kamba_agr`: o que ela toca e do `platform` — a
    `platform.entitlements` (passo 2), a `platform.tenants` (`get_store_info`) e
    a `platform.tool_audit` (passo 7) —, e o `kamba_agr` **nao tem `USAGE` no
    `platform`**, de proposito (KAM-026).
    """
    return _ligar(ambiente, autocommit=False, nome=NOME_DAS_TOOLS)


def ligar_para_llm(ambiente: Any = None) -> Any:
    """A ligacao do gateway de LLM (KAM-030). Transaccional, papel `kamba_app`.

    **A quinta tomada, e nao a das tools**, pela razao que a tabela deste modulo
    da para a das tools nao ser a da leitura: o `kamba_core.tenant_guard` recusa
    uma segunda transaccao na mesma ligacao (`LigacaoEmUso`), e uma chamada ao
    modelo acontece **dentro** de um no do grafo que pode ter uma invocacao de
    tool a meio. Partilhada, a linha de `dat.llm_call_log` rebentava por uma
    razao que nao tem nada a ver com ela — e e precisamente a linha que o
    criterio 5 exige que exista.

    Papel `kamba_app` e nao `kamba_agr`: o que ela toca e a `dat.llm_call_log`, e
    o `GRANT INSERT` por coluna da revisao `0023` e para o `kamba_app`. O
    `kamba_agr` nao ganha nada no `dat`, pela mesma razao por que nao tem `USAGE`
    no `platform` (KAM-026): o papel que guarda o estado das conversas nao tem
    por onde chegar ao custo de ninguem.
    """
    return _curta(ambiente)


def ligar_para_handoff(ambiente: Any = None) -> Any:
    """A ligacao da retoma do *handoff* (KAM-034). Transaccional, `kamba_app`.

    **A sexta tomada, e pela razao das duas anteriores**: o
    `kamba_core.tenant_guard` recusa uma segunda transaccao na mesma ligacao
    (`LigacaoEmUso`), e uma retoma corre **ao mesmo tempo** que turnos de outras
    conversas — a tranca serializa por `thread_id`, nao o processo. Partilhada
    com a leitura da palavra, um `/internal/resume` e um `/internal/turn`
    concorrentes rebentavam um ao outro.

    Papel `kamba_app` e nao `kamba_agr`: o que ela toca e a `platform.handoffs`
    (`UPDATE (status, resumed_at)`, revisao `0011`) e a `platform.conversations`
    (`SELECT`, para o vinculo ao *thread*), e o `kamba_agr` **nao tem `USAGE` no
    `platform`**, de proposito (KAM-026).

    A varredura dos prazos **nao** usa esta: atravessa *tenants*, corre como
    `kamba_batch`, e recebe a ligacao de quem a chama — como o
    `retencao.varrer` do KAM-026, e pela mesma razao. Dar ao processo do AGR um
    terceiro papel para uma varredura que corre fora de qualquer pedido era
    alargar o que o servico pode fazer pelo resto do tempo.
    """
    return _ligar(ambiente, autocommit=False, nome=NOME_DO_HANDOFF)


def ligar_para_eventos(ambiente: Any = None) -> Any:
    """A ligacao do consumidor de eventos (KAM-038). Transaccional, `kamba_app`.

    **A setima tomada, e pela razao das tres anteriores**: o
    `kamba_core.tenant_guard` recusa uma segunda transaccao na mesma ligacao
    (`LigacaoEmUso`), e um evento e consumido **ao mesmo tempo** que turnos de
    outras conversas — a tranca serializa por `thread_id`, nao o processo.

    Papel `kamba_app` e nao `kamba_agr`: o que ela toca e a
    `platform.events_consumed` (`SELECT, INSERT`), a `platform.events_dlq`
    (`INSERT`) e a `platform.conversations` (`SELECT`), e o `kamba_agr` **nao
    tem `USAGE` no `platform`**, de proposito (KAM-026). Os tres privilegios
    existem desde a revisao `0005` e a `0009`; nao ha migracao neste ticket.

    **Transaccional e nao `autocommit`**, apesar de o `consumir` do KAM-006
    mandar `BEGIN`, `COMMIT` e `ROLLBACK` como instrucoes: o
    `LigacaoDoConsumo` traduz as tres na API do condutor, e a razao esta na
    *docstring* dele — em `autocommit` o `tenant_guard.tx` recusava a ligacao, e
    a leitura da conversa e a entrada na DLQ precisam dele.
    """
    return _curta(ambiente)


def ligar_para_checkpoint(ambiente: Any = None) -> Any:
    """A ligacao do checkpointer, com o papel proprio (KAM-026).

    `autocommit` **nao**: o `_correr_sincrono` do `checkpointer.py` confirma
    cada instrucao, e um `aput` seguido de um `aput_writes` que falhasse a meio
    tem de deixar o checkpoint escrito — e a propria interface que o diz, ao
    separar os dois metodos.
    """
    return _ligar(
        ambiente,
        autocommit=False,
        nome=NOME_DO_CHECKPOINTER,
        papel=PAPEL_DO_CHECKPOINTER,
        var_senha=VAR_SENHA_AGR,
    )


def ligar_para_concierge(ambiente: Any = None) -> Any:
    """A ligacao do modo concierge (KAM-114). Transaccional, `kamba_app`.

    **A oitava tomada, e pela razao das quatro anteriores**: o
    `kamba_core.tenant_guard` recusa uma segunda transaccao na mesma ligacao
    (`LigacaoEmUso`), e uma decisao de rascunho corre **ao mesmo tempo** que
    turnos de outras conversas — a tranca serializa por `thread_id`, nao o
    processo.

    **E nao se partilha com a do `handoff`**, que e do mesmo papel e serviria em
    privilegio: um `/internal/draft-decision` e um `/internal/resume`
    concorrentes rebentavam um ao outro, e as duas rotas existem ao mesmo tempo.

    Papel `kamba_app`: o que ela toca e a `platform.draft_decisions`
    (`SELECT`, `INSERT` e `UPDATE` por coluna, revisao `0024`), e o `kamba_agr`
    **nao tem `USAGE` no `platform`**, de proposito (KAM-026).

    A varredura dos prazos **nao** usa esta: atravessa *tenants*, corre como
    `kamba_batch` e recebe a ligacao de quem a chama — a mesma linha que o
    `ligar_para_handoff` escreveu, e pela mesma razao.
    """
    return _ligar(ambiente, autocommit=False, nome=NOME_DO_CONCIERGE)


def ligar_para_accoes(ambiente: Any = None) -> Any:
    """A ligacao do portao das accoes sensiveis do dono (KAM-211). `kamba_app`.

    **A nona tomada, e nao a de leitura**: o `confirmar` **escreve** — o
    `UPDATE ... RETURNING` da `owner_actions` —, e uma tomada com o nome da
    leitura a escrever partia em silencio no dia em que a leitura apontasse para
    uma replica ou ganhasse `default_transaction_read_only` (achado 10 da
    revisao adversarial do KAM-211). A `PortaDeConfirmacao` abre uma por
    confirmacao e fecha-a.

    Papel `kamba_app`: e a quem a revisao `0070` concede `SELECT, INSERT` e o
    `UPDATE (estado, confirmada_at)` na `owner_actions`, e o `SELECT (papel,
    papel_mudou_at)` na `contacts`.
    """
    return _curta(ambiente)


def ligar_para_saida(ambiente: Any = None) -> Any:
    """A ligacao da saida do turno (KAM-224). Transaccional, `kamba_app`.

    **A decima tomada, e nao a das accoes**: o `send` de um turno e a
    confirmacao de um botao correm ao mesmo tempo em conversas diferentes, e o
    `kamba_core.tenant_guard` recusa uma segunda transaccao na mesma ligacao. A
    `SaidaPorEvento` abre uma por envio e fecha-a, pela razao da
    `PortaDeConfirmacao`.

    Papel `kamba_app`: e a quem a revisao `*_resposta_do_agr.py` concede o
    `INSERT` na `agent_replies`, e a `0004` o `EXECUTE` na `evt_emitir`.
    """
    return _curta(ambiente)


def ligar_para_mensagens(ambiente: Any = None) -> Any:
    """A ligacao da leitura da mensagem de um turno (KAM-223). `kamba_app`.

    Transaccional, porque a leitura corre em `tenant_guard.tx` (o RLS da
    `platform.agent_messages` le o `app.tenant_id`). Uma por leitura, pela razao
    da `ligar_para_saida`: o `LeitorDeMensagens` abre-a e fecha-a.

    Papel `kamba_app`: e a quem a revisao da `agent_messages` concede o
    `SELECT`; o `kamba_agr` nao tem `USAGE` no `platform` (KAM-026).
    """
    return _curta(ambiente)


def ligar_para_o_estado_da_venda(ambiente: Any = None) -> Any:
    """A ligacao de quem escreve em que ponto ficou a venda (KAM-416). `kamba_app`.

    Uma por escrita, aberta e fechada pela `GuardaDoEstadoDaVenda`, pela razao da `ligar_para_saida`.
    """
    return _curta(ambiente)
