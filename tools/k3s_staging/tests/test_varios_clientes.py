"""Doze clientes ao mesmo tempo em `staging` (KAM-625): o guiao sobre o do G2, e o veredicto com um Assistente falso."""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import time
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, varios_clientes

RAIZ = Path(__file__).resolve().parents[3]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
HORA = "2027-01-01T12:00:00Z"
AGORA = "2027-01-01T12:00:05.000Z"


class Falhou(Exception):
    pass


def correr(*, calados: int = 0, erradas: int = 0, por_enviar: int = 0, estado: int = 200, sessoes=(3, 2), registo_agr: str = "",
           registo_shim: str = "", codigo: int = 0, pods=(("pod/a", "pod/b"),), rajadas: list | None = None) -> tuple[str | None, list]:
    """O passo que falhou, ou `None`, e o traco. Cada `calados` e um cliente da rajada dos doze que nao teve resposta."""
    traco, nascidos, listas = [], [], list(pods)

    def cliente():
        c = mock.Mock(contacto="c%d" % len(nascidos), numero="999", bsuid="ZZ", escritas=["t"], wamids=[])
        nascidos.append(c)
        return c

    def no_pod(deployment, codigo_node, entrada):
        corpos = json.loads(entrada)
        if rajadas is not None:
            rajadas.append((deployment, corpos))
        return mock.Mock(returncode=0, stdout=json.dumps({"inicio": 1000, "estados": [estado] * len(corpos)}))

    def sql(instrucao):
        if "q:vias" in instrucao:
            return [["10.0.0.%d" % n, str(s)] for n, s in enumerate(sessoes)]
        if "q:rajada" in instrucao:
            quem = re.findall(r"'(c\d+)'", instrucao.split("AND criado_at")[0])
            dos_doze = len(quem) > 1
            return [[c, str(1000 + n * 100), "" if dos_doze and n < por_enviar else str(1200 + n * 100),
                     "f" if dos_doze and n < erradas else "t", "1"]
                    for n, c in enumerate(quem) if not (dos_doze and n < calados)]
        raise AssertionError(instrucao)

    def kubectl(*argumentos, **_):
        return mock.Mock(returncode=codigo, stdout=registo_agr if argumentos[argumentos.index("-c") + 1] == "agr" else registo_shim)

    def exigir(passo, ok, _razao, **_):
        if not ok:
            raise Falhou(passo)

    espaco = {"json": json, "re": re, "time": time, "secrets": secrets, "base64": base64, "Falhou": Falhou, "Cliente": cliente, "sql": sql,
              "um": lambda _: "t", "TENANT": "t", "ESPACO": "e", "WABA": "w", "TELEFONE_ID": "f", "INICIO": time.monotonic(),
              "kubectl": kubectl, "no_pod": no_pod, "pods_de": lambda _: listas.pop(0) if len(listas) > 1 else listas[0],
              "hora": lambda: HORA, "esperar": lambda f, _s=0: f(), "emitir": lambda passo, _ok, **ids: traco.append((passo, ids)),
              "NODE_RAJADA": "node"}
    exec(jornada.FUNCOES + varios_clientes.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    espaco["exigir"] = exigir
    with mock.patch.object(time, "sleep"), mock.patch.object(os, "getloadavg", return_value=(1.0, 2.0, 3.0), create=True):
        try:
            espaco["medir_os_varios_clientes"]()
        except Falhou as falha:
            return str(falha), traco
    return None, traco


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = varios_clientes.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "<guiao>", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_varios_clientes()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            varios_clientes.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            varios_clientes.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_os_numeros_sao_os_do_codigo(self) -> None:
        agr = (RAIZ / "services/agr/src/kamba_agr/checkpointer.py").read_text(encoding="utf-8")
        shim = (RAIZ / "packages/core-ts/src/agr/contrato.ts").read_text(encoding="utf-8")
        vias = re.search(r"^VIAS: Final = (\d+)$", agr, re.M).group(1)
        prazo = int(re.search(r"^export const PRAZO_DA_VAGA_MS = ([\d_]+);$", shim, re.M).group(1).replace("_", ""))
        self.assertIn(f"\nVIAS = {vias}\n", varios_clientes.MEDICAO)
        self.assertGreater(int(re.search(r"^ESPERA_DA_RAJADA = (\d+)$", varios_clientes.MEDICAO, re.M).group(1)), prazo / 1000)


class TestMedicao(unittest.TestCase):
    def test_certo_passa_e_diz_a_espera(self) -> None:
        rajadas: list = []
        espera = json.dumps({"ts": AGORA, "level": "info", "outcome": "tecto_do_tenant"})
        antiga = json.dumps({"ts": "2027-01-01T11:00:00.000Z", "level": "info", "outcome": "tecto_do_tenant"})
        falhou, traco = correr(rajadas=rajadas, registo_shim=espera + "\n" + antiga)
        self.assertIsNone(falhou)
        self.assertEqual([(d, len(c)) for d, c in rajadas], [("gwy", 1), ("gwy", 12)])
        ditos = dict(traco)
        self.assertEqual(ditos["doze ao mesmo tempo"]["ate_a_resposta"], {"mediana_ms": 1600, "ultimo_ms": 2100})
        self.assertEqual(ditos["doze ao mesmo tempo"]["ate_ao_envio"]["ultimo_ms"], 2300)
        # Dois Pods do shim, com uma linha desta rajada em cada um: a de antes nao conta.
        self.assertEqual(ditos["o que se passou por dentro"]["turnos_a_espera_de_vaga"], 2)

    def test_o_que_esta_errado_falha(self) -> None:
        self.assertEqual(correr(calados=1)[0], "doze ao mesmo tempo: todos com resposta")
        self.assertEqual(correr(erradas=1)[0], "doze ao mesmo tempo: a resposta certa")
        self.assertEqual(correr(por_enviar=1)[0], "doze ao mesmo tempo: todas no envio")
        self.assertIn("o GWY nao aceitou", correr(estado=503)[0])
        self.assertIn("nao se leu", correr(codigo=1)[0])

    def test_sem_vaga_de_ligacao_falha(self) -> None:
        linha = json.dumps({"ts": AGORA, "level": "error", "error_code": "uvicorn.error:SemVagaDeLigacao"})
        self.assertEqual(correr(registo_agr=linha)[0], "nenhum turno sem ligacao a base")
        self.assertIsNone(correr(registo_agr=linha.replace(AGORA, "2027-01-01T11:00:00.000Z"))[0])

    def test_ligacoes_a_mais_ou_a_versao_antiga_falham(self) -> None:
        for sessoes in ((4, 2), (1, 1), ()):
            self.assertEqual(correr(sessoes=sessoes)[0], "as ligacoes que gravam o estado")

    def test_um_pod_trocado_e_inconclusivo(self) -> None:
        antes = ("pod/a", "pod/b")
        # Duas leituras antes, duas para os registos, e a do fim ja com outro Pod.
        self.assertEqual(correr(pods=(antes,) * 4 + (("pod/a", "pod/c"),))[0], "os mesmos Pods")


if __name__ == "__main__":
    unittest.main()
