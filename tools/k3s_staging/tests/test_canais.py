"""A rota dos canais em `staging` (KAM-443): o guiao sobre o do G2, o veredicto, e o codigo do Pod contra um processo falso."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, canais, conversa, jornada

RAIZ = Path(__file__).resolve().parents[3]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
CERTOS = {"nao_v4": 400, "v4": 503, "sem_credencial": 401, "webhook": 404, "webhook_interna": 404, "borda": 404}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = canais.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_canais()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                canais.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            canais.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def correr(estados: dict[str, int], contagens: tuple[str, str] = ("3", "3"), saida: str | None = None) -> tuple[bool, dict[str, bool]]:
    emitidos: dict[str, bool] = {}
    linha = json.dumps({r: {"estado": e, "desfecho": "x"} for r, e in estados.items()}) if saida is None else saida
    espaco = {"TENANT": "t", "TRACO": "x", "Falhou": Falhou, "json": json, "NODE_DOS_CANAIS": "",
              "um": mock.Mock(side_effect=contagens), "no_pod": lambda *_: mock.Mock(stdout=linha + "\n", returncode=0),
              "emitir": lambda passo, ok, **_: emitidos.__setitem__(passo, ok)}
    exec(canais.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
    try:
        espaco["medir_os_canais"]()
    except Falhou:
        return False, emitidos
    return True, emitidos


class TestMedicao(unittest.TestCase):
    def test_passa_com_as_seis_respostas_e_a_base_igual(self) -> None:
        passou, emitidos = correr(CERTOS)
        self.assertTrue(passou, emitidos)
        self.assertEqual(len(emitidos), 7)

    def test_cada_resposta_errada_reprova(self) -> None:
        for rotulo in CERTOS:
            with self.subTest(rotulo):
                self.assertFalse(correr({**CERTOS, rotulo: 200})[0])

    def test_uma_tentativa_escrita_ou_um_pod_calado_reprova(self) -> None:
        self.assertFalse(correr(CERTOS, contagens=("3", "4"))[0])
        self.assertFalse(correr(CERTOS, saida="")[0])


class Gwy(BaseHTTPRequestHandler):
    """Como o GWY sem Meta: a credencial primeiro, a versao depois."""

    def do_POST(self) -> None:
        corpo = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.headers.get("x-kamba-interno") != "segredo-de-ensaio":
            estado = 401
        else:
            estado = 503 if corpo["session_info"]["sessionInfoVersion"] == "3" else 400
        self.send_response(estado)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_: object) -> None:
        pass


@unittest.skipUnless(shutil.which("node"), "sem node")
class TestCodigoDoPod(unittest.TestCase):
    def test_o_ligador_verdadeiro_da_os_estados_e_nao_mostra_a_credencial(self) -> None:
        servidor = HTTPServer(("127.0.0.1", 0), Gwy)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        feito = subprocess.run(  # noqa: S603
            [shutil.which("node"), "--input-type=module", "-e", canais.NODE], cwd=RAIZ,  # o WORKDIR da imagem
            input=json.dumps({"tenant": "6f1d1c1e-0000-4000-8000-000000000001", "traco": "ensaio"}), capture_output=True, text=True,
            timeout=60, check=False,
            env={"PATH": "/usr/bin:/bin", "ONBOARDING_GWY_INTERNO_URL": f"http://127.0.0.1:{servidor.server_port}",
                 "KAMBA_SECRET_GWY_CANAIS_TOKEN": "segredo-de-ensaio"})
        self.assertEqual(feito.returncode, 0, feito.stderr[-800:])
        lidos = json.loads(feito.stdout)
        self.assertEqual({r: lidos[r]["estado"] for r in ("nao_v4", "v4", "sem_credencial")},
                         {"nao_v4": 400, "v4": 503, "sem_credencial": 401})
        self.assertIsNone(re.search("segredo-de-ensaio", feito.stdout + feito.stderr))

    def test_nem_a_borda_nem_o_webhook_veem_a_credencial(self) -> None:
        """O Caddy escreve os cabecalhos no registo, e so esconde os que conhece; o `gwy` ja nao a tem (KAM-515)."""
        pedidos = dict(re.findall(r"pedir\('(http://[^']+)', ([^,]+),", canais.NODE))
        self.assertEqual(pedidos, dict.fromkeys(("http://gwy:3000", "http://gwy:3010", "http://proxy-tls:8443"), "'medicao-sem-valor'"))


if __name__ == "__main__":
    unittest.main()
