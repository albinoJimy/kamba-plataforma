"""Os servicos como `staging` os instala, para o ensaio da loja nova (KAM-557).

O comando e o ambiente de cada processo leem-se do compose de `staging` (`k3s_staging.fonte`), de onde saem os
manifestos. O ensaio da so o que o deploy da: os valores dos segredos e das ligacoes, **e so aos nomes que o compose
declara**. Uma variavel que o codigo le e o compose nao tem falta aqui como faltava la: foi assim que a pagina de ligar
o numero nunca existiu em ambiente nenhum, com todos os ensaios verdes.

O que muda, e porque, esta todo no `TROCAS` e no `Enderecos`. O ambiente do *gate* nao passa para os processos.
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from tests_entrada import node
from tests_integracao.base import ARRANQUE, esperar_por, porta_livre, responde

RAIZ = node.RAIZ
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import fonte, valores  # noqa: E402

#: O que o ensaio poe por cima do compose, por servico. Cada linha diz porque nao vem de la.
TROCAS: dict[str, dict[str, str]] = {
    # A porta das metricas e fixa no codigo: duas pilhas na mesma maquina chocavam.
    "gwy": {"GWY_METRICS_PORT": "0"},
    # A volta do lote e de um minuto; a loja passa por mais de dez.
    "onboarding-lote": {"LOTE_INTERVALO_MS": "1000"},
    # O endereco do LiteLLM e a omissao do codigo, e aqui o LiteLLM esta noutro.
    "agr": {"KAMBA_LLM_PROXY_URL": "http://litellm:4000"},
}
#: O `node` do ensaio corre o TypeScript; a imagem corre o mesmo ficheiro ja compilado.
COMPILADOS = {"services/onboarding-web/dist/provisionamento.js": "services/onboarding-web/src/provisionamento.ts"}
#: Os segundos nomes do compose.
ALIAS = {"onboarding-lote-interno": "onboarding-lote"}


class Enderecos:
    """`servico:porta` do compose para uma porta desta maquina. Os `de_fora` sao os do ensaio, e dao-se ao construir."""

    def __init__(self, de_fora: Mapping[str, int]) -> None:
        self._de_fora, self._nossas = dict(de_fora), {}

    def propria(self, servico: str, porta: str) -> int:
        """A porta em que o servico escuta. Pode haver uma peca do ensaio a frente dele: ver o `Leitor`."""
        chave = f"{ALIAS.get(servico, servico)}:{porta}"
        if chave not in self._nossas:
            porta_nova = porta_livre()
            while porta_nova in self._nossas.values():  # sorteiam-se todas antes de alguem as ocupar
                porta_nova = porta_livre()
            self._nossas[chave] = porta_nova
        return self._nossas[chave]

    def traduzir(self, valor: str, servicos: Mapping[str, object]) -> str:
        def trocar(m: re.Match[str]) -> str:
            if m[0] in self._de_fora:
                return f"127.0.0.1:{self._de_fora[m[0]]}"
            return f"127.0.0.1:{self.propria(m[1], m[2])}" if ALIAS.get(m[1], m[1]) in servicos else m[0]

        return re.sub(r"(?<![\w.-])([a-z][a-z0-9-]*):(\d{2,5})\b", trocar, valor)


class Instalacao:
    def __init__(self, cofre: Mapping[str, str], de_fora: Mapping[str, int], certificado: Path) -> None:
        self.cofre, self.certificado = dict(cofre), str(certificado)
        self.enderecos = Enderecos(de_fora)
        self.servicos = fonte.ler(RAIZ)
        configuracao = valores.Configuracao(RAIZ)
        self._entregues = {*configuracao.valores, *valores.Classificacao(RAIZ, self.servicos, configuracao).base}
        self.processos: dict[str, node.Processo] = {}
        self.portas: dict[str, int] = {}

    def _do_deploy(self, servico: str, nome: str, expressao: str) -> str:
        """`${X:?...}` pede o valor; `${X:-y}` sem ele da `y`, que e o que o servico recebe quando ninguem o preencheu."""
        if nome in self.cofre and self._o_no_entrega(expressao):
            return self.cofre[nome]
        achado = re.fullmatch(r"\$\{\w+:-(.*)\}", expressao, re.S)
        if achado is None:
            raise AssertionError(f"{servico}: o compose exige {nome}, e o cofre do ensaio nao a tem")
        return achado[1]

    def _o_no_entrega(self, expressao: str) -> bool:
        """O que o compose tem por opcional so chega ao servico se o `configuracao.yaml` o disser, ou se outro o exigir."""
        [(pedido, operador, _)] = valores.interpolados(expressao)
        return operador.endswith("?") or pedido in self._entregues

    def ambiente(self, nome: str) -> dict[str, str]:
        servico = self.servicos[nome]
        dito = {**servico.literais, **{n: self._do_deploy(nome, n, e) for n, e in servico.do_deploy.items()}, **TROCAS.get(nome, {})}
        pronto = {}
        for variavel, valor in dito.items():
            if variavel in ("HOST", "LOTE_INTERNO_HOST"):
                valor = "127.0.0.1"
            elif variavel == "KAMBA_DB_HOST":
                valor = os.environ["KAMBA_DB_HOST"]
            elif variavel == "KAMBA_DB_PORT":
                valor = os.environ["KAMBA_DB_PORT"]
            elif re.fullmatch(r"(\w+_)?PORT", variavel):
                valor = str(self.enderecos.propria(nome, valor))
            elif variavel != "NO_PROXY" and variavel not in self.cofre:
                self._conferir_o_proxy(nome, variavel, valor, dito)
                valor = self.enderecos.traduzir(valor, self.servicos)
                for origem, destino, _ in servico.volumes:
                    if valor == destino or valor.startswith(destino + "/"):
                        valor = str((RAIZ / fonte.BASE_DO_COMPOSE / origem).resolve()) + valor[len(destino):]
            pronto[variavel] = valor
        # So os terceiros do ensaio: a lista de autoridades da maquina nao lhes serve.
        pronto |= {"NODE_EXTRA_CA_CERTS": self.certificado, "SSL_CERT_FILE": self.certificado}
        return pronto | {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", tempfile.gettempdir())}

    @staticmethod
    def _conferir_o_proxy(nome: str, variavel: str, valor: str, dito: Mapping[str, str]) -> None:
        """Um servico nosso fora do `NO_PROXY` ia pelo `proxy-saida`, que o recusa. Aqui sao todos `127.0.0.1`: ve-se antes."""
        if dito.get("NODE_USE_ENV_PROXY") != "1" or variavel in ("HTTP_PROXY", "HTTPS_PROXY"):
            return
        for anfitriao in re.findall(r"https?://([a-z][a-z0-9-]*):\d", valor):
            if anfitriao not in dito["NO_PROXY"].split(","):
                raise AssertionError(f"{nome}: {variavel} aponta para {anfitriao}, que falta no NO_PROXY")

    def arrancar(self, nome: str) -> None:
        """Lanca o servico com o comando do compose. Nao espera por ele: ver o `esperar`."""
        programa, *resto = self.servicos[nome].comando
        ambiente = self.ambiente(nome)
        if programa == "python":
            programa = sys.executable
            # O do `services/agr/Dockerfile`.
            ambiente["PYTHONPATH"] = os.pathsep.join(str(RAIZ / p) for p in ("libs/py-core/src", "services/agr/src", "tools"))
        else:
            node._ligar_modulos(("node_modules", "/".join(resto[-1].split("/")[:2]) + "/node_modules"))  # na copia das mutacoes
        if any(p in COMPILADOS for p in resto):
            # O tecto do compose mediu-se com o compilado; em TypeScript o `node` guarda ainda o que transforma, e a 2026-12-29
            # morreu a 22,5 dos 24 MB. shortcut: a memoria nao se mede aqui; quem a mede e o `db/ensaio_dono.py`, com o compilado.
            ambiente["NODE_OPTIONS"] = re.sub(r"--max-old-space-size=\d+", "--max-old-space-size=64", ambiente["NODE_OPTIONS"])
        porta = next((int(v) for n, v in ambiente.items() if re.fullmatch(r"(\w+_)?PORT", n)
                      and n not in ("KAMBA_DB_PORT", "GWY_METRICS_PORT", "LOTE_INTERNO_PORT")), None)
        if porta is None:
            raise AssertionError(f"{nome}: o compose nao diz a porta")
        registo = Path(tempfile.gettempdir()) / f"kamba-{nome}-{secrets.token_hex(3)}.log"
        aberto = registo.open("w", encoding="utf-8", errors="replace", newline="\n")
        self.processos[nome] = node.Processo(
            subprocess.Popen([programa, *(COMPILADOS.get(p, p) for p in resto)], cwd=RAIZ, env=ambiente,
                             stdout=aberto, stderr=subprocess.STDOUT),
            None, registo, aberto, porta,
        )
        self.portas[nome] = porta

    def esperar(self) -> None:
        for nome, processo in self.processos.items():
            if not esperar_por(lambda: responde(self.portas[nome]) or not processo.vivo(), ARRANQUE) or not processo.vivo():  # noqa: B023
                raise AssertionError(f"{nome}: nao arrancou com o ambiente de staging{processo.diagnostico()}")

    def parar(self) -> None:
        for processo in self.processos.values():
            processo.pedir_que_pare()
        for processo in self.processos.values():
            processo.parar()
