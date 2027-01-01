"""Como correr o GWY e o *worker* de entrada — que sao Node — a partir da suite.

O padrao e o de `db/tests_eventos/node.py`, com **uma diferenca que importa**:
ali lanca-se um programa de ensaio escrito para a suite (`publicador_runner.ts`),
e aqui lancam-se os **processos de producao** — `services/gwy/src/server.ts` e
`services/worker-canal/src/entrada.ts`, sem uma linha de codigo de teste pelo
meio. A razao e o que o KAM-013 tem de provar: «o 200 so e devolvido depois de o
*job* estar enfileirado» e «com Redis indisponivel o GWY responde 503 e nunca
200» sao propriedades do servidor HTTP a falar com uma fila a serio, e um
programa de ensaio que as imitasse provava-se a si proprio.

Por isso a suite tem de saber lancar dois servicos em pastas diferentes, e e a
unica diferenca de forma face ao `tests_eventos`: o `cwd` e um argumento.

Onde corre: com `node` no `PATH` (o CI tem-no; a accao `preparar` instala-o).
Sem `node` — o caso de uma maquina de desenvolvimento em Windows — corre-se a
imagem oficial **na rede do gate**, e ai a base e a fila tem-se pelo **nome do
contentor**, nao pela porta publicada.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

#: A mesma imagem e o mesmo digest dos outros dois `node.py`, pela mesma razao:
#: e a versao de `.node-version`, e `ci/supply-chain/imagens.yaml` declara-a por
#: **ficheiro** — nao se reimporta de la para que o gate 11 encontre a constante
#: aqui tambem.
IMAGEM_NODE = (
    "ghcr.io/albinojimy/kamba/espelho/node:24.21.0-trixie-slim"
    "@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66"
)

VARIAVEL_DA_REDE = "KAMBA_GATE_REDE"
VARIAVEL_DO_ANFITRIAO = "KAMBA_DB_HOST_NA_REDE"
VARIAVEL_DA_FILA = "KAMBA_GATE_FILA"
VARIAVEL_DOS_MODULOS = "KAMBA_RAIZ_NODE_MODULES"

#: Onde a pasta dos registos entra no contentor. Nao e o caminho do anfitriao:
#: um `C:\\...` do lado de dentro e lido pelo Docker como `src:dst:mode`.
PASTA_DOS_REGISTOS = "/registos"


class SemAmbienteDoGate(RuntimeError):
    """Falta o que `db/gate_bd.py` define."""


def _exigir(nome: str) -> str:
    valor = os.environ.get(nome, "")
    if not valor:
        raise SemAmbienteDoGate(
            f"{nome} nao esta definida. A suite de entrada corre o GWY e o worker "
            "contra a base e a fila do gate; `python db/gate_bd.py --suite "
            "tests_entrada` levanta-as e define-a."
        )
    return valor


def na_rede() -> bool:
    """Sem `node` no `PATH`, corre-se em contentor, na rede do gate."""
    return shutil.which("node") is None


def _raiz_dos_modulos() -> Path:
    return Path(os.environ.get(VARIAVEL_DOS_MODULOS) or RAIZ)


def _ligar_modulos(pastas: tuple[str, ...]) -> None:
    origem = _raiz_dos_modulos()
    if origem == RAIZ:
        return
    for relativo in pastas:
        destino = RAIZ / relativo
        if not destino.exists():
            destino.symlink_to(origem / relativo, target_is_directory=True)


def url_da_base(papel: str = "app") -> str:
    """`postgres://...` para um processo da suite.

    `app` e a omissao porque e o papel do *worker* de entrada: tem `SELECT` e
    `INSERT` em `inbound_events`, `INSERT` em `unrouted_events` e `UPDATE` so
    em `processado_at`. Corre-lo como `batch` nao falhava por RLS — estas duas
    tabelas nao tem — mas escondia exactamente o que esta suite tem de medir:
    que os privilegios da revisao `0008` bastam e nao sobram.
    """
    papeis = {
        "app": ("kamba_app", "KAMBA_SECRET_DB_APP_PASSWORD"),
        "batch": ("kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"),
        # KAM-014: o *worker* de entrada passou a montar o CHR, que abre tres
        # ligacoes com tres papeis. O `resolver` responde
        # `phone_number_id -> tenant` **antes** de haver contexto e corre a
        # guarda de arranque do ADR-011; a `identity` resolve o contacto.
        "resolver": ("kamba_resolver", "KAMBA_SECRET_DB_RESOLVER_PASSWORD"),
        "identity": ("kamba_identity", "KAMBA_SECRET_DB_IDENTITY_PASSWORD"),
        # KAM-404: o consumidor dos reembolsos abre e fecha casos com o papel do PAY.
        "pay": ("kamba_pay", "KAMBA_SECRET_DB_PAY_PASSWORD"),
    }
    nome, variavel = papeis[papel]
    senha = os.environ[variavel]
    if na_rede():
        anfitriao, porta = _exigir(VARIAVEL_DO_ANFITRIAO), "5432"
    else:
        anfitriao = os.environ.get("KAMBA_DB_HOST", "127.0.0.1")
        porta = os.environ.get("KAMBA_DB_PORT", "5432")
    base = os.environ["KAMBA_DB_NAME"]
    # A palavra-passe vai na URL porque e assim que o `pg` a aceita; a URL passa
    # pelo **ambiente** do processo, nunca pela linha de comandos.
    return f"postgres://{nome}:{senha}@{anfitriao}:{porta}/{base}"


#: A primeira porta que se sorteia. O `fetch` do Node recusa a 10080 sem chegar a ligar («bad port», da norma do
#: WHATWG), e e a ultima da lista dele: um servico la posto responde ao `/healthz` do ensaio e a nenhum dos nossos.
PRIMEIRA_PORTA = 10_081


def porta_livre() -> int:
    """Uma porta livre em `127.0.0.1`, **fora** da gama efemera (32768 a 60999 no Linux) e das que o `fetch` recusa.

    Pedir a porta 0 ao sistema da uma da gama de onde saem tambem as ligacoes a base e a fila: entre fecha-la aqui e o
    servico a abrir, uma delas podia fica-la, e o servico morria no arranque (gate G1 do PR 785, parte 3).
    """
    for _ in range(100):
        porta = PRIMEIRA_PORTA + secrets.randbelow(30_000 - PRIMEIRA_PORTA)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tomada:
            try:
                tomada.bind(("127.0.0.1", porta))
            except OSError:
                continue
            return porta
    raise AssertionError(f"nenhuma porta livre entre {PRIMEIRA_PORTA} e 29999")


def chaves_de_identidade() -> dict[str, str]:
    """As duas chaves que o `EnvKeyProvider` do KAM-008 le do ambiente.

    O *worker* de entrada arranca o modulo de identidade desde o KAM-014 (o
    braco `chr` do encaminhador resolve contactos), e `Identidade.arrancar`
    recusa sem chaves. Nao ha identidade a resolver **nesta** suite — os corpos
    sao os do KAM-013 e nenhum traz um `phone_number_id` conhecido —, mas o
    processo tem de arrancar.

    A forma do valor e `<kid>:<base64 de 32 octetos>`, que e a que o
    `chaves.ts` le. Geram-se nesta execucao: nenhuma chave de ensaio vive em
    ficheiro, e o nome das variaveis vem do inventario (`ops/secrets-inventory`)
    pela mesma regra que o provedor usa — `KAMBA_SECRET_` mais a referencia em
    maiusculas.
    """
    import base64

    def chave(kid: str) -> str:
        return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode('ascii')}"

    return {
        "KAMBA_SECRET_PEPPER_CONTACT_HMAC": chave("k-entrada"),
        "KAMBA_SECRET_KEK_CONTACT_DEK": chave("kek-entrada"),
    }


def url_da_fila() -> str:
    if na_rede():
        return f"redis://{_exigir(VARIAVEL_DA_FILA)}:6379"
    anfitriao = os.environ.get("KAMBA_FILA_HOST", "127.0.0.1")
    porta = os.environ["KAMBA_FILA_PORT"]
    return f"redis://{anfitriao}:{porta}"


class Processo:
    """Um servico a correr, o que ele escreveu, e as duas formas de o terminar.

    O que ele escreve vai para um **ficheiro** e nao para um `PIPE`, pela mesma
    razao medida em `tests_eventos/node.py`: um `PIPE` que ninguem le enche-se e
    o processo bloqueia, e um `PIPE` so se le depois de o processo terminar — o
    que deixava a suite a afirmar «nao respondeu 503» sem poder dizer porque.
    """

    def __init__(
        self,
        popen: subprocess.Popen,
        contentor: str | None,
        registo: Path,
        aberto,
        porta: int | None = None,
        porta_das_metricas: int | None = None,
    ) -> None:
        self.popen = popen
        self.contentor = contentor
        self.registo = registo
        self.porta = porta
        #: A porta **interna** do `/metrics`. O GWY tem duas desde a revisao
        #: adversarial do KAM-013: a publica so leva o `/wa/webhook`, porque
        #: `inbound_queue_depth` nessa porta e o atraso da plataforma ao
        #: alcance de quem alcanca a Internet.
        self.porta_das_metricas = porta_das_metricas
        self._aberto = aberto

    def vivo(self) -> bool:
        return self.popen.poll() is None

    def texto(self) -> str:
        try:
            return self.registo.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def linhas(self) -> list[dict]:
        """As linhas JSON do *logger*. As outras (erros do Node) ficam de fora."""
        import json as _json

        encontradas = []
        for linha in self.texto().splitlines():
            try:
                dados = _json.loads(linha)
            except ValueError:
                continue
            if isinstance(dados, dict):
                encontradas.append(dados)
        return encontradas

    def diagnostico(self, limite: int = 2000) -> str:
        estado = "vivo" if self.vivo() else f"morto ({self.popen.poll()})"
        return f"\n--- {self.registo.stem} ({estado}) ---\n{self.texto()[-limite:]}\n---"

    def _fechar(self) -> None:
        if self._aberto is not None:
            try:
                self._aberto.close()
            except OSError:
                pass
            self._aberto = None

    def matar(self) -> None:
        """`SIGKILL`: morre a meio, sem fechar nada."""
        if self.contentor is not None:
            subprocess.run(["docker", "kill", "--signal", "KILL", self.contentor], capture_output=True)
        else:
            self.popen.kill()
        self.popen.wait(timeout=60)
        self._fechar()

    def pedir_que_pare(self) -> None:
        """`SIGTERM`, sem esperar por ele."""
        if self.contentor is not None:
            subprocess.run(
                ["docker", "kill", "--signal", "TERM", self.contentor], capture_output=True
            )
        else:
            self.popen.terminate()

    def parar(self) -> str:
        self.pedir_que_pare()
        try:
            self.popen.wait(timeout=60)
        except subprocess.TimeoutExpired:
            if self.contentor is not None:
                subprocess.run(
                    ["docker", "kill", "--signal", "KILL", self.contentor],
                    capture_output=True,
                )
            self.popen.kill()
            try:
                self.popen.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass
        texto = self.texto()
        self._fechar()
        return texto


def lancar(
    pasta: str,
    guiao: str,
    extra: dict[str, str],
    rotulo: str,
    porta: int | None = None,
    porta_das_metricas: int | None = None,
    limites: tuple[str, str] | None = None,
    argumentos: tuple[str, ...] = (),
) -> Processo:
    """Lanca `node <guiao> <argumentos>` em `pasta` (relativa a raiz). Nao espera por ele.

    `porta` e a porta que o processo publica, quando tem servidor HTTP. Em
    contentor, publica-se **so em 127.0.0.1**: um `-p 3000:3000` sem anfitriao
    abria a porta na rede local da maquina de quem corre o gate.

    `limites` e `(memoria, cpus)` no formato do compose (`"256m"`, `"0.5"`), e
    vai no `docker run` — **no arranque, e nao depois**: o V8 dimensiona o
    *heap* pela memoria que ve ao arrancar. Medido com a `IMAGEM_NODE` (KAM-084):
    sem limite, `heap_size_limit` de 2 240 MiB; com `--memory 256m` no arranque,
    259 MiB. Um `docker update` depois deixa o *heap* dimensionado para a VM, e o
    processo cresce ate o cgroup o matar. Sem `node` no `PATH` e so assim que
    se aplica; com `node` local, ignora-se.
    """
    registo = Path(tempfile.gettempdir()) / f"kamba-{rotulo}-{secrets.token_hex(3)}.log"
    ambiente = dict(os.environ)
    ambiente.update(extra)
    aberto = registo.open("w", encoding="utf-8", errors="replace", newline="\n")

    if not na_rede():
        _ligar_modulos(("node_modules", f"{pasta}/node_modules"))
        return Processo(
            subprocess.Popen(
                ["node", guiao, *argumentos],
                cwd=RAIZ / pasta,
                env=ambiente,
                stdout=aberto,
                stderr=subprocess.STDOUT,
            ),
            None,
            registo,
            aberto,
            porta,
            porta_das_metricas,
        )

    contentor = f"kamba-{rotulo}-{secrets.token_hex(3)}"
    comando = [
        "docker", "run", "--rm", "--name", contentor,
        "--network", _exigir(VARIAVEL_DA_REDE),
        "--volume", f"{RAIZ}:/repo:ro",
        "--volume", f"{registo.parent}:{PASTA_DOS_REGISTOS}",
        "--workdir", f"/repo/{pasta}",
    ]
    if limites is not None:
        memoria, cpus = limites
        comando += ["--memory", memoria, "--memory-swap", memoria, "--cpus", cpus]
    modulos = _raiz_dos_modulos()
    if modulos != RAIZ:
        for relativo in ("node_modules", f"{pasta}/node_modules"):
            comando += ["--volume", f"{modulos / relativo}:/repo/{relativo}:ro"]
    for publicada in (porta, porta_das_metricas):
        if publicada is None:
            continue
        # So em `127.0.0.1`: o gate nao abre portas na rede de quem o corre.
        comando += ["--publish", f"127.0.0.1:{publicada}:{publicada}"]
        ambiente["HOST"] = "0.0.0.0"
    # **As variaveis de `extra` passam todas, uma a uma, e nao por prefixo.**
    # Isto foi um defeito medido: o filtro era
    # `nome.startswith(("KAMBA_", "PORT", "HOST", "NODE_"))`, e o
    # `ENTRADA_PORT` do *worker* nao casa nenhum deles — o processo arrancava,
    # escutava na porta por omissao (3013) e a porta publicada apontava para
    # outra. Doze testes falharam com «o worker de entrada nao arrancou»
    # enquanto o registo dele dizia `service_started`. O GWY passava porque usa
    # `PORT`, que casava o filtro por acidente.
    #
    # As do ambiente geral continuam por prefixo: sao as que `gate_bd.py` poe
    # (`KAMBA_*`) e as que o Node le por si (`NODE_*`).
    nomes = set(extra) | {
        nome
        for nome in ambiente
        if nome.startswith(("KAMBA_", "NODE_")) or nome in ("PORT", "HOST")
    }
    for nome in sorted(nomes):
        valor = ambiente.get(nome)
        if valor is not None:
            comando += ["--env", f"{nome}={valor}"]
    comando += [IMAGEM_NODE, "node", guiao, *argumentos]
    return Processo(
        subprocess.Popen(
            comando, env=ambiente, stdout=aberto, stderr=subprocess.STDOUT
        ),
        contentor,
        registo,
        aberto,
        porta,
        porta_das_metricas,
    )
