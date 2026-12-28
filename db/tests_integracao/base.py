"""Base da suite do gate 5 (KAM-335): cada servico como processo, contra dependencias reais.

    python db/gate_bd.py --suite tests_integracao      # ou: make ci-5

O gate 8 prova as bibliotecas e o esquema contra um PostgreSQL real; esta suite
prova o que ele nao prova: que o **processo** de cada servico, lancado pelo
comando do `Dockerfile` dele e sem uma linha de codigo de ensaio no meio, arranca
contra a base e a fila de verdade, passa as guardas de arranque, responde ao
`/healthz` dentro do contrato, e faz **uma** ida pela sua superficie que toca a
dependencia. O que cada classe prova, e porque nao esta no 8, esta na lista
fechada de `docs/ci.md` §2.

Tres regras, todas do criterio 3 do ticket:

1. **Falha, nao salta.** `exigir_ambiente` levanta `AssertionError`, e nao
   `SkipTest`, quando falta a base descartavel ou a fila — e verifica-as antes de
   aplicar migracoes ou arrancar processos, para que o ensaio negativo
   (`db/gate5_negativo.py`) custe segundos. O `correr_suite.py` trata um salto
   como falha, mas um salto nao diz o que faltou.
2. **Os processos sao os de producao.** Os Node pelo `tests_entrada/node.py`
   (com `node` no `PATH`, ou a imagem oficial na rede do gate); o AGR por
   `python -m kamba_agr`, que e o `CMD` do `Dockerfile` dele. A excepcao e o
   `test_offboarding_fila.py`, que corre um ensaio do `core-ts` contra a fila
   (decisao do fundador de 2026-12-10, «Vai para o gate 5»).
3. **Os segredos nascem aqui.** Cada valor e gerado nesta execucao, passa ao
   processo pelo ambiente e morre com ele; nenhum vive em ficheiro.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import ligacao
from tests.base import BASE_DESCARTAVEL, alembic_ok, em_head
from tests_entrada import node

RAIZ = node.RAIZ
sys.path.insert(0, str(RAIZ / "tools"))

import healthz_check  # noqa: E402

#: Segundos a esperar que um processo comece a responder. Nao e alvo de
#: latencia: e a tolerancia do `tests_entrada`, pela mesma razao (sem `node` no
#: `PATH`, cada arranque e um `docker run` que monta o repositorio).
ARRANQUE = 180.0

#: Os papeis que os servicos usam, com a variavel da palavra-passe que o
#: `gate_bd.py` gera. Lista fechada: um papel que nao esteja aqui e um servico a
#: ligar-se com um papel que esta suite nao sabe medir.
PAPEIS = {
    "app": ("kamba_app", "KAMBA_SECRET_DB_APP_PASSWORD"),
    "batch": ("kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"),
    "resolver": ("kamba_resolver", "KAMBA_SECRET_DB_RESOLVER_PASSWORD"),
    "identity": ("kamba_identity", "KAMBA_SECRET_DB_IDENTITY_PASSWORD"),
    "pay_hooks": ("kamba_pay_hooks", "KAMBA_SECRET_DB_PAY_HOOKS_PASSWORD"),
    "pay_encomendas": ("kamba_pay_encomendas", "KAMBA_SECRET_DB_PAY_ENCOMENDAS_PASSWORD"),
}

_BASE_PRONTA = False


def exigir_ambiente() -> None:
    """A base descartavel e a fila, ou `AssertionError` com o que falta."""
    em_falta = []
    if os.environ.get("KAMBA_DB_NAME", "") != BASE_DESCARTAVEL:
        em_falta.append(f"KAMBA_DB_NAME={BASE_DESCARTAVEL}")
    for nome in ("KAMBA_DB_HOST", "KAMBA_DB_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        if not os.environ.get(nome, ""):
            em_falta.append(nome)
    if not os.environ.get("KAMBA_FILA_PORT", "").isdigit():
        em_falta.append("KAMBA_FILA_PORT")
    if em_falta:
        raise AssertionError(
            "o gate 5 corre os servicos contra uma base e uma fila reais, e faltam: "
            f"{', '.join(em_falta)}. Corra `python db/gate_bd.py --suite "
            "tests_integracao`, que as levanta."
        )


def preparar_base() -> None:
    """Papeis e migracoes ate `head`, uma vez por processo de suite."""
    global _BASE_PRONTA
    if _BASE_PRONTA:
        return
    import bootstrap

    bootstrap.aplicar()
    if not em_head():
        alembic_ok("upgrade", "head")
    _BASE_PRONTA = True


def url_da_base(papel: str) -> str:
    """`postgres://...` para um processo, com o papel dado.

    O anfitriao e o do `node.url_da_base`: a porta publicada com `node` no
    `PATH`, o nome do contentor na rede do gate sem ele.
    """
    nome, variavel = PAPEIS[papel]
    senha = os.environ[variavel]
    if node.na_rede():
        anfitriao, porta = os.environ["KAMBA_DB_HOST_NA_REDE"], "5432"
    else:
        anfitriao, porta = os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]
    return f"postgres://{nome}:{senha}@{anfitriao}:{porta}/{os.environ['KAMBA_DB_NAME']}"


def chave_de_32() -> str:
    """Uma chave HMAC em base64, 32 octetos: a forma que os aneis do core-ts leem."""
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


def porta_livre() -> int:
    """Uma porta livre em `127.0.0.1`, **fora** da gama efemera (32768 a 60999 no Linux).

    Pedir a porta 0 ao sistema da uma da gama de onde saem tambem as ligacoes a base e a fila: entre fecha-la aqui e o
    servico a abrir, uma delas podia fica-la, e o servico morria no arranque (gate G1 do PR 785, parte 3).
    """
    for _ in range(100):
        porta = 10_000 + secrets.randbelow(20_000)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tomada:
            try:
                tomada.bind(("127.0.0.1", porta))
            except OSError:
                continue
            return porta
    raise AssertionError("nenhuma porta livre entre 10000 e 29999")


def responde(porta: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/healthz", timeout=2) as resposta:
            return resposta.status == 200
    except (urllib.error.URLError, OSError):
        return False


def esperar_por(condicao, limite: float, intervalo: float = 0.3) -> bool:
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(intervalo)
    return bool(condicao())


def pedir(
    metodo: str,
    porta: int,
    caminho: str,
    corpo: bytes | None = None,
    cabecalhos: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    pedido = urllib.request.Request(
        f"http://127.0.0.1:{porta}{caminho}",
        data=corpo,
        method=metodo,
        headers=cabecalhos or {},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=30) as resposta:
            return resposta.status, resposta.read()
    except urllib.error.HTTPError as erro:
        return erro.code, erro.read()


def lancar_python(modulo: str, extra: dict[str, str], rotulo: str, porta: int) -> node.Processo:
    """`python -m <modulo>` na raiz, com o `PYTHONPATH` do `Dockerfile` do AGR.

    O registo vai para um ficheiro, pela razao do `node.Processo`: um `PIPE` que
    ninguem le enche-se e o processo bloqueia.
    """
    registo = Path(tempfile.gettempdir()) / f"kamba-{rotulo}-{secrets.token_hex(3)}.log"
    ambiente = dict(os.environ)
    ambiente["PYTHONPATH"] = os.pathsep.join(
        str(RAIZ / parte) for parte in ("libs/py-core/src", "services/agr/src", "tools")
    )
    ambiente.update(extra)
    aberto = registo.open("w", encoding="utf-8", errors="replace", newline="\n")
    processo = subprocess.Popen(
        [sys.executable, "-m", modulo],
        cwd=RAIZ,
        env=ambiente,
        stdout=aberto,
        stderr=subprocess.STDOUT,
    )
    return node.Processo(processo, None, registo, aberto, porta)


class ComServico(unittest.TestCase):
    """Base e fila prontas; os processos da classe arrancados uma vez."""

    #: O nome do servico no contrato do `/healthz` (o `service` da resposta).
    SERVICO = ""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_ambiente()
        preparar_base()
        cls.admin = ligacao.ligar("admin")
        cls.admin.autocommit = True
        cls.processos: list[node.Processo] = []
        try:
            cls.arrancar()
        except BaseException:
            cls._parar()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._parar()

    @classmethod
    def _parar(cls) -> None:
        for processo in cls.processos:
            processo.parar()
        admin = getattr(cls, "admin", None)
        if admin is not None:
            admin.close()
            cls.admin = None

    @classmethod
    def arrancar(cls) -> None:
        raise NotImplementedError

    @classmethod
    def esperar_que_responda(cls, processo: node.Processo, porta: int) -> None:
        if not esperar_por(lambda: responde(porta) or not processo.vivo(), ARRANQUE):
            raise AssertionError(f"{processo.registo.stem}: nao respondeu{processo.diagnostico()}")
        if not processo.vivo():
            raise AssertionError(
                f"{processo.registo.stem}: morreu no arranque{processo.diagnostico()}"
            )

    def cursor(self):
        return self.admin.cursor()

    def assertHealthzConforme(self, porta: int, servico: str | None = None) -> None:
        """O `/healthz` contra o contrato, pelo mesmo verificador do `make smoke`."""
        problemas = healthz_check.check(
            servico or self.SERVICO, porta, "127.0.0.1", healthz_check._validator(), 3, 1.0
        )
        self.assertEqual(problemas, [], "o /healthz nao cumpre o contrato")

    def assertRegistou(self, processo: node.Processo, outcome: str) -> None:
        vistos = [linha.get("outcome") for linha in processo.linhas()]
        self.assertIn(outcome, vistos, f"sem `{outcome}` no registo{processo.diagnostico()}")


def json_de(corpo: bytes) -> dict:
    try:
        return json.loads(corpo or b"{}")
    except ValueError:
        return {"_bruto": corpo[:200].decode("utf-8", "replace")}
