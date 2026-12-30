"""O processo que tira a base do servidor (KAM-575).

```text
postgres     archive_command   ->  /arquivo/fila/<segmento>       (infra/backup/entregar-ao-pgbackrest.sh)
copia-base   volta, 5 em 5 s   ->  pgbackrest archive-push         apaga da fila o que o destino confirmou
             trabalho          ->  copia completa ao domingo, diferencial nos outros dias
                               ->  restauro mensal numa pasta descartavel, conferido
             /metrics          ->  as idades, contadas na hora em que o Prometheus as le
```

**Tudo o que falha ve-se por uma idade que cresce**, e nao por um contador de erros: uma copia que falhou,
uma que nunca correu e um processo preso dao o mesmo alerta. Uma idade que nunca comecou e infinita.

**Uma perda conta na idade do arquivo.** Enquanto a copia seguinte nao se faz, perder o servidor e voltar ao
instante da perda, por muito que os segmentos de depois tenham chegado.

**Uma base reposta escreve noutra linha temporal.** Ate haver uma copia completa dela, um restauro so volta ao
que as copias do servidor antigo tem. Por isso manda-se primeiro a historia da linha e faz-se logo a completa.

**Uma batida por minuto.** Sem escritas o PostgreSQL nao fecha segmentos, e uma base parada parecia um
arquivo parado. A batida e uma transaccao vazia: obriga a fechar um, prova o caminho todo, e no restauro diz
ate que minuto se voltou.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .metricas import (
    METRICA_COMPLETA_IDADE,
    METRICA_COPIA_IDADE,
    METRICA_FILA,
    METRICA_RESTAURO_DEBITO,
    METRICA_RESTAURO_DURACAO,
    METRICA_RESTAURO_IDADE,
    METRICA_WAL_IDADE,
    MetricasDeBackup,
)
from .reposicao import Reposta, esvaziar, repor
from .repositorio import CopiaFalhou, Correr, Guardado, copia_devida, executar, ler_guardado

VOLTA_S = 5.0
BATIDA_S = 60.0
PRAZO_DO_SEGMENTO_S = 120.0
PRAZO_DA_COPIA_S = 6 * 3600.0
#: Depois de uma copia falhada. Depois de um restauro falhado, um dia.
REPETIR = timedelta(minutes=15)
REPETIR_O_RESTAURO = timedelta(days=1)
#: O `periodo_dias` do `infra/backup/cobertura.yaml`.
PERIODO_DO_RESTAURO = timedelta(days=30)
#: O ensaio nao pode levar o disco ao ponto em que o `entregar-ao-pgbackrest.sh` deita segmentos fora (15%).
LIVRE_DEPOIS_DO_ENSAIO = 0.20
#: Quanto pode faltar no fim de um restauro: o RPO de 5 minutos.
PERDA_MAXIMA = timedelta(minutes=5)

#: (o que aconteceu, erro ou nada). O nome e fechado: nao leva valores.
Registar = Callable[[str, BaseException | None], None]


def _agora() -> datetime:
    return datetime.now(timezone.utc)


class Estado:
    """O que tem de sobreviver a um reinicio: `estado.json`, ao lado da fila."""

    def __init__(self, ficheiro: Path) -> None:
        self._ficheiro = ficheiro
        try:
            self._dados: dict[str, str] = json.loads(ficheiro.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Perdido ou estragado, tudo esta em divida: e o lado seguro.
            self._dados = {}

    def ler(self, nome: str) -> datetime | None:
        valor = self._dados.get(nome)
        return datetime.fromisoformat(valor) if valor else None

    def maior_linha(self, linha: int) -> int:
        maior = max(linha, int(self._dados.get("linha", 0)))
        if str(maior) != self._dados.get("linha"):
            self._dados["linha"] = str(maior)
            self._gravar()
        return maior

    def escrever(self, nome: str, valor: datetime | None) -> None:
        self._dados.pop(nome, None)
        if valor is not None:
            self._dados[nome] = valor.isoformat()
        self._gravar()

    def _gravar(self) -> None:
        novo = self._ficheiro.with_suffix(".novo")
        novo.write_text(json.dumps(self._dados), encoding="utf-8")
        os.replace(novo, self._ficheiro)


class Copia:
    def __init__(
        self,
        *,
        entrega: Path,
        descartavel: Path,
        correr: Correr,
        bater: Callable[[], int],
        pg_wal: Path,
        restaurar: Callable[[Path], Reposta],
        metricas: MetricasDeBackup,
        registar: Registar,
        agora: Callable[[], datetime] = _agora,
    ) -> None:
        self._entrega, self._descartavel = entrega, descartavel
        self._fila, self._pg_wal = entrega / "fila", pg_wal
        self._correr, self._bater, self._restaurar = correr, bater, restaurar
        self._metricas, self._registar, self._agora = metricas, registar, agora
        self._fila.mkdir(parents=True, exist_ok=True)
        self._trinco = threading.Lock()
        self._estado = Estado(entrega / "estado.json")
        self._guardado = Guardado()
        self._pronto = False
        self._linha: int | None = None
        self._historias: set[str] = set()
        self._esperar_ate: dict[str, datetime] = {}

    # -- o arquivo ---------------------------------------------------------

    def preparar(self) -> None:
        """Cria a *stanza*, que se pode repetir, e so depois aceita segmentos."""
        self._correr(["--no-online", "stanza-create"], PRAZO_DO_SEGMENTO_S)
        ligado = self._entrega / "ligado"
        if not ligado.exists():
            # O que a base fechou sem ele nao ficou em lado nenhum.
            self._dever_uma_copia(self._agora())
            ligado.touch()
        self._pronto = True

    def _marcar(self, nome: str, desde: datetime) -> None:
        with self._trinco:
            if self._estado.ler(nome) is None:
                self._estado.escrever(nome, desde)

    def _dever_uma_copia(self, desde: datetime) -> None:
        self._marcar("perda", desde)

    def bater(self) -> None:
        self._linha = self._bater()

    def _mandar_a_historia(self) -> None:
        """O servidor que recuperou a base nao arquivava, e sem a historia da linha nova o destino nao a conhece."""
        for historia in sorted(self._pg_wal.glob("*.history")):
            if historia.name not in self._historias:
                self._correr(["archive-push", str(historia)], PRAZO_DO_SEGMENTO_S)
                self._historias.add(historia.name)

    def despachar(self) -> int:
        """Leva a fila por ordem e pára no primeiro que falhe. Devolve quantos foram."""
        self._mandar_a_historia()
        levados = 0
        for nome in sorted(p.name for p in self._fila.iterdir() if not p.name.startswith(".")):
            segmento = self._fila / nome
            fechado = datetime.fromtimestamp(segmento.stat().st_mtime, timezone.utc)
            self._correr(["archive-push", str(segmento)], PRAZO_DO_SEGMENTO_S)
            # Primeiro a hora e so depois o apagar: ao contrario, uma queda no meio perdia a hora.
            with self._trinco:
                self._estado.escrever("arquivado", fechado)
            segmento.unlink()
            levados += 1
        return levados

    # -- as copias e o restauro --------------------------------------------

    def ver_o_destino(self) -> None:
        self._guardado = ler_guardado(self._correr(["--output=json", "info"], PRAZO_DO_SEGMENTO_S))

    def _maior_linha(self, linha: int) -> int:
        with self._trinco:
            return self._estado.maior_linha(linha)

    def trabalhar(self) -> str | None:
        """Uma coisa em divida de cada vez, e nada antes da hora de repetir. Devolve o que fez."""
        agora = self._agora()
        self.ver_o_destino()
        perdido = self._entrega / "perdido"
        if perdido.exists():
            # Tira-se a marca antes de copiar: uma perda durante a copia volta a po-la.
            self._dever_uma_copia(min(agora, datetime.fromtimestamp(perdido.stat().st_mtime, timezone.utc)))
            perdido.unlink()
            self._registar("segmentos_perdidos", None)
        linha = self._linha
        if linha is not None:
            # A mais nova que este servidor ou o destino ja viram. O `info` nao conta as historias, e o estado conta.
            maior = max(self._maior_linha(linha), int((self._guardado.segmento or "0")[:8], 16))
            if linha < maior:
                # Alguem voltou a base antiga depois de a reposta ter comecado a copiar. Um restauro segue a linha mais
                # nova, que e a outra, e nao traz o que se escreve aqui. Os segmentos continuam a sair: com
                # `repor.py --linha` traz. Ate la a idade do arquivo cresce, e o alerta toca.
                self._marcar("abandonada", agora)
                raise CopiaFalhou(f"a base escreve na linha temporal {linha} e ja houve a {maior} (RB-K08 §3.3)")
            with self._trinco:
                self._estado.escrever("abandonada", None)
        if self._guardado.linha is not None and linha is not None and linha != self._guardado.linha:
            # E o que se provou com o servidor antigo nao vale para este.
            self._dever_uma_copia(agora)
            with self._trinco:
                self._estado.escrever("restauro", None)
        tipo = copia_devida(self._guardado, agora, houve_perda=self._estado.ler("perda") is not None, linha=linha)
        if tipo is not None and self._pode("copia", agora):
            self._copiar(tipo, agora)
            return tipo
        ultimo = self._estado.ler("restauro")
        if (
            tipo is None
            and (ultimo is None or agora - ultimo >= PERIODO_DO_RESTAURO)
            and self._pode("restauro", agora)
        ):
            self.ensaiar_restauro()
            return "restauro"
        return None

    def _pode(self, o_que: str, agora: datetime) -> bool:
        return agora >= self._esperar_ate.get(o_que, agora)

    def _copiar(self, tipo: str, agora: datetime) -> None:
        self._esperar_ate["copia"] = agora + REPETIR
        self._correr([f"--type={tipo}", "--no-expire-auto", "backup"], PRAZO_DA_COPIA_S)
        with self._trinco:
            self._estado.escrever("perda", None)
        # So se espera depois de uma que falhou: uma perda logo a seguir pede outra ja.
        del self._esperar_ate["copia"]
        self._registar("copia_feita", None)
        self.ver_o_destino()
        try:
            self._correr(["expire"], PRAZO_DA_COPIA_S)
        except CopiaFalhou as exc:
            # A copia esta feita. Um destino que nao deixa apagar apaga ele, pela regra dos 35 dias.
            self._registar("expirar_recusado", exc)

    def ensaiar_restauro(self) -> None:
        """Repoe a base numa pasta descartavel, confere-a, guarda o resultado e deita-a fora."""
        inicio = self._agora()
        self._esperar_ate["restauro"] = inicio + REPETIR_O_RESTAURO
        resultado: dict[str, Any] = {"inicio": inicio.isoformat(), "octetos": self._guardado.octetos}
        desfecho = "falhado"
        try:
            esvaziar(self._descartavel)
            self._descartavel.mkdir(parents=True, exist_ok=True)
            disco = shutil.disk_usage(self._descartavel)
            # A percentagem e a do `df`, que e a que a entrega le: conta so o que se pode usar.
            if disco.free - self._guardado.octetos * 1.3 < (disco.used + disco.free) * LIVRE_DEPOIS_DO_ENSAIO:
                desfecho = "inconclusivo"
                raise CopiaFalhou("sem espaco para ensaiar o restauro")
            reposta = self._restaurar(self._descartavel / "base")
            resultado |= asdict(reposta)
            # Sem transaccoes depois da copia, voltou-se ao fim dela: e o que acontece logo a seguir a uma.
            voltou = self._guardado.ultima if reposta.ate is None else datetime.fromisoformat(reposta.ate)
            if voltou is None or inicio - voltou > PERDA_MAXIMA:
                raise CopiaFalhou("o restauro voltou a um instante velho de mais")
            segundos = reposta.copiar_s + reposta.recuperar_s
            self._metricas.definir(METRICA_RESTAURO_DURACAO, segundos)
            self._metricas.definir(METRICA_RESTAURO_DEBITO, self._guardado.octetos * 8 / 1e6 / max(reposta.copiar_s, 0.001))
            with self._trinco:
                self._estado.escrever("restauro", inicio)
            desfecho = "ok"
            self._registar("restauro_conferido", None)
        finally:
            esvaziar(self._descartavel)
            self._metricas.contar_desfecho(desfecho)
            pasta = self._entrega / "restauros"
            pasta.mkdir(exist_ok=True)
            resultado["desfecho"] = desfecho
            (pasta / f"{inicio:%Y%m%dT%H%M%SZ}.json").write_text(json.dumps(resultado), encoding="utf-8")

    # -- o que se ve -------------------------------------------------------

    def medir(self) -> None:
        """As idades na hora da leitura: com a volta presa numa ligacao, continuam a crescer."""
        agora = self._agora()

        def idade(quando: datetime | None) -> float:
            return float("inf") if quando is None else max(0.0, (agora - quando).total_seconds())

        desde = [self._estado.ler("arquivado"), *(x for n in ("perda", "abandonada") if (x := self._estado.ler(n)))]
        self._metricas.definir(METRICA_WAL_IDADE, max(map(idade, desde)))
        self._metricas.definir(METRICA_COPIA_IDADE, idade(self._guardado.ultima))
        self._metricas.definir(METRICA_COMPLETA_IDADE, idade(self._guardado.completa))
        self._metricas.definir(METRICA_RESTAURO_IDADE, idade(self._estado.ler("restauro")))
        fila = 0
        for p in self._fila.iterdir():
            try:
                fila += p.stat().st_size
            except FileNotFoundError:
                pass  # Foi levado entretanto.
        self._metricas.definir(METRICA_FILA, fila)

    # -- as duas voltas ----------------------------------------------------

    def arquivar_ate(self, parar: threading.Event) -> None:
        proxima = 0.0
        while not parar.is_set():
            try:
                if not self._pronto:
                    self.preparar()
                if time.monotonic() >= proxima:
                    proxima = time.monotonic() + BATIDA_S
                    self.bater()
                self.despachar()
            except (CopiaFalhou, OSError, ValueError) as exc:
                self._registar("arquivo_falhou", exc)
                parar.wait(VOLTA_S * 2)
            parar.wait(VOLTA_S)

    def trabalhar_ate(self, parar: threading.Event) -> None:
        while not parar.is_set():
            # Sem saber em que linha temporal a base escreve, uma base reposta passava pela do servidor antigo.
            sabe = self._pronto and self._linha is not None
            if sabe:
                try:
                    self.trabalhar()
                except Exception as exc:  # noqa: BLE001 - uma copia falhada nao pode levar o arquivo com ela
                    self._registar("trabalho_falhou", exc)
            parar.wait(BATIDA_S if sabe else VOLTA_S)


#: Escreve, e diz a linha temporal. **E fecha o segmento se a base nao fecha nenhum ha 90 s**: depois de arrancar, o
#: `archive_timeout` so comeca a contar no primeiro `checkpoint`, ate 5 minutos depois (medido num cluster). Com uma
#: entrega a falhar nao fecha nada: cada segmento preso fica no `pg_wal`.
_BATIDA = """
SELECT left(pg_walfile_name(pg_current_wal_lsn()), 8),
       CASE WHEN coalesce(last_archived_time, '-infinity') < now() - interval '90 s'
             AND coalesce(last_failed_time, '-infinity') <= coalesce(last_archived_time, '-infinity')
            THEN pg_switch_wal() END
  FROM pg_current_xact_id(), pg_stat_archiver
"""


def batida(ambiente: Mapping[str, str], base: str) -> Callable[[], int]:
    """Uma transaccao vazia. Devolve a linha temporal em que a base escreve."""

    def bater() -> int:
        return int(executar(
            "batida",
            ["psql", "-X", "-q", "-A", "-t", "-U", "kamba_copia", "-d", base,
             "-c", _BATIDA],
            {**ambiente, "PGCONNECT_TIMEOUT": "10"}, 30,
        ).split("|")[0], 16)

    return bater


def restaurador(correr: Correr, ambiente: Mapping[str, str], conferir: Callable[[], dict[str, int]]) -> Callable[[Path], Reposta]:
    return lambda pasta: repor(pasta, correr=correr, ambiente=ambiente, conferir=conferir)
