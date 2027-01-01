"""O que o servidor mede sozinho (KAM-608): a lista versionada serve, e nenhuma medicao dela pede mais do que a conta pode."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, cli, lote, no_servidor, reserva_cli, valores, yaml_estrito

RAIZ = Path(__file__).resolve().parents[3]
AQUI = Path(no_servidor.__file__).parent
CONHECIDAS = frozenset({"carrinho", "frases", "escolhas"})


def medicoes() -> frozenset[str]:
    """As que o `lote` conhece, ditas pelo proprio `cli`."""
    visto: list[frozenset[str]] = []
    with mock.patch.object(no_servidor, "ler", side_effect=lambda _r, c: visto.append(c) or []), \
            contextlib.redirect_stdout(io.StringIO()):
        cli.main(["--root", str(RAIZ), "pedido"])
    return visto[0]


class TestPedido(unittest.TestCase):
    def ler(self, dados: object, cru: str | None = None) -> list[dict]:
        with tempfile.TemporaryDirectory() as pasta:
            ficheiro = Path(pasta) / no_servidor.PEDIDO
            ficheiro.parent.mkdir(parents=True)
            ficheiro.write_text(json.dumps(dados) if cru is None else cru, encoding="utf-8")
            return no_servidor.ler(Path(pasta), CONHECIDAS)

    def test_o_ficheiro_versionado_serve(self) -> None:
        no_servidor.ler(RAIZ, medicoes())

    def test_dois_pedidos_e_nenhum(self) -> None:
        dois = [{"pedido": "lote-66", "medicoes": ["frases", "carrinho"]}, {"pedido": "lote-67", "medicoes": ["frases"]}]
        self.assertEqual(self.ler(dois), dois)
        self.assertEqual(self.ler([]), [])
        with tempfile.TemporaryDirectory() as pasta:
            self.assertEqual(no_servidor.ler(Path(pasta), CONHECIDAS), [])

    def test_o_que_nao_serve_recusa_e_nunca_passa_por_nada_a_medir(self) -> None:
        bom = {"pedido": "bom", "medicoes": ["frases"]}
        for dados in (
            "a", 1, {"pedido": "a"}, {"pedido": "a", "medicoes": [], "x": 1}, {"pedido": "a", "medicoes": []},
            {"pedido": "", "medicoes": ["frases"]}, {"pedido": "A b", "medicoes": ["frases"]}, {"pedido": 1, "medicoes": ["frases"]},
            {"pedido": "a`\n", "medicoes": ["frases"]}, {"pedido": "a", "medicoes": "frases"}, {"pedido": "a", "medicoes": ["x"]},
            {"pedido": "a", "medicoes": ["frases", "frases"]}, {"pedido": "a", "medicoes": [1]},
            {"pedido": "a", "medicoes": ["escolhas"]},
        ):
            with self.subTest(dados=dados), self.assertRaises(aplicar.Recusado):
                self.ler([bom, dados])
        for dados in (bom, None, [bom, bom]):
            with self.subTest(dados=dados), self.assertRaises(aplicar.Recusado):
                self.ler(dados)
        with self.assertRaises(aplicar.Recusado):
            self.ler([], cru="{")
        with mock.patch.object(no_servidor, "MAXIMO", 1), self.assertRaises(aplicar.Recusado):
            self.ler([{"pedido": "a", "medicoes": ["frases", "carrinho"]}])


class TestPermissoes(unittest.TestCase):
    def test_as_que_ficam_de_fora_existem(self) -> None:
        self.assertEqual(set(no_servidor.FORA) - medicoes(), set())

    def test_nenhuma_das_que_correm_pede_mais_do_que_a_conta_pode(self) -> None:
        """Le o verbo de cada `kubectl(` dos modulos que o servidor corre, e dos que eles juntam ao guiao."""
        papel = next(o for o in yaml_estrito.ler((RAIZ / "infra/k3s/release/medir.yaml").read_text(encoding="utf-8"))["items"]
                     if o["kind"] == "Role" and o["metadata"]["namespace"] == "kamba-staging")
        podem = {v for r in papel["rules"] for v in r["verbs"]}
        self.assertEqual(podem, {"get", "list", "watch", "create", "patch"})
        self.assertEqual({r["resources"][0] for r in papel["rules"] if "create" in r["verbs"]}, {"pods/exec"})
        fora = {n.replace("-", "_") for n in no_servidor.FORA}
        dentro = {n.replace("-", "_") for n in medicoes()} - fora | {"jornada", "conversa", "stock", "reposicao", "limite"}
        vistos: dict[str, set[str]] = {}
        for nome in sorted(dentro):
            texto = (AQUI / f"{nome}.py").read_text(encoding="utf-8")
            for args in re.findall(r"kubectl\(((?:[^()]|\([^()]*\))*)", texto):
                palavras = re.findall(r'"([a-z]+)"', args.replace('"-n", "kube-system"', ""))
                if palavras:
                    vistos.setdefault(palavras[0], set()).add(nome)
            for outro in fora:
                self.assertNotRegex(texto, rf"\b{outro}\.MEDICAO\b", f"{nome} junta o guiao de {outro}")
        # O `apply` e so o do registo do dono desviado, no `jornada`: um `patch` de um ConfigMap com nome no papel.
        self.assertEqual(vistos.pop("apply"), {"jornada"})
        self.assertEqual(set(vistos), {"get", "exec", "logs"}, vistos)


class TestAqui(unittest.TestCase):
    def test_o_destino_aqui_corre_sem_ssh(self) -> None:
        self.assertEqual(valores.transporte_ssh(valores.AQUI, Path("/dev/null")), valores.DAQUI)
        self.assertEqual(valores.transporte_ssh("no", Path("k"))[0], "ssh")
        # O cofre e o Doppler pedem o servidor verdadeiro: ali `aqui` e so um nome.
        self.assertEqual(valores.transporte_ssh(valores.AQUI, Path("k"), doppler=True)[0], "ssh")
        self.assertEqual(valores.transporte_ssh(valores.AQUI, Path("k"), conhecido=True)[0], "ssh")

    def test_o_guiao_corre_mesmo_por_ele(self) -> None:
        transporte = valores.transporte_ssh(valores.AQUI, Path("/dev/null"))
        self.assertEqual(valores.correr_no_no(transporte, "import sys; sys.exit(7)"), 7)

    def test_o_tecto_de_uma_cobre_todas_as_que_correm(self) -> None:
        """Lido do tempo que cada `comando` da ao guiao: uma medicao mais longa do que isto partia a conta do `--prazo`."""
        maiores = {}
        for nome in medicoes() - set(no_servidor.FORA):
            modulo = __import__(f"k3s_staging.{nome.replace('-', '_')}", fromlist=["x"])
            texto = Path(modulo.__file__).read_text(encoding="utf-8")
            tempos = re.findall(r"correr_no_no\([^\n]*\n?[^\n]*tempo=(?:TEMPO_COM_PESSOA_S if opcoes.com_pessoa else )?([\w.]+)", texto)
            self.assertTrue(tempos, nome)
            for dito in tempos:
                maiores[nome] = eval(dito, {**vars(modulo)})  # noqa: S307 — um numero ou uma constante nossa
        self.assertLessEqual(max(maiores.values()) + valores.ESPERA_DA_REPOSICAO_S, lote.TECTO_DE_UMA_S, maiores)

    def a_parar(self, guiao: str, tempo: float = 60) -> tuple[int, str]:
        """O guiao por baixo de um processo como o do `cli`, e um `SIGTERM` ao grupo quando ele diz que comecou."""
        programa = ("import pathlib, sys\nfrom k3s_staging import valores\nvalores.esperar_pelo_guiao()\n"
                    f"c = valores.correr_no_no(valores.DAQUI, {guiao!r}, tempo={tempo}, em_directo=True)\n"
                    "print('codigo', c, valores.parado(), flush=True)\n"
                    "try:\n    valores.correr_no_no(valores.DAQUI, 'print(1)')\nexcept Exception as e:\n    print(type(e).__name__)\n")
        with subprocess.Popen([sys.executable, "-c", programa], cwd=RAIZ / "tools", stdout=subprocess.PIPE, text=True,
                              start_new_session=True) as processo:
            self.assertEqual(processo.stdout.readline(), "comecou\n")
            if tempo == 60:
                os.killpg(processo.pid, signal.SIGTERM)
            resto = processo.stdout.read()
        return processo.returncode, resto

    # O «comecou» sai ja dentro do `try`: antes dele, com a maquina carregada, o sinal podia chegar entre os dois.
    GUIAO = "import time\ntry:\n    print('comecou', flush=True)\n    time.sleep(50)\nfinally:\n    time.sleep(0.3)\n    print('reposto', flush=True)\n"

    def test_um_sigterm_deixa_o_guiao_repor_e_nada_comeca_depois(self) -> None:
        self.assertEqual(self.a_parar(self.GUIAO), (0, "reposto\ncodigo 143 True\nRecusado\n"))

    def test_o_tempo_esgotado_tambem_deixa_repor(self) -> None:
        self.assertEqual(self.a_parar(self.GUIAO, 1), (0, f"reposto\ncodigo {valores.TEMPO_ESGOTADO} False\n1\n"))

    def test_sem_git_a_reserva_diz_que_e_do_servidor(self) -> None:
        with mock.patch.object(reserva_cli.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(reserva_cli._quem(RAIZ), "o servidor")


class TestPassosVermelhos(unittest.TestCase):
    CODIGO = 'emitir("o total | certo", ok)\nexigir(\'a flag\', ok)\nemitir("fim", ok)\nemitir("c", 1)\nemitir("d", 1)'

    def passos(self, *linhas: dict) -> list[str]:
        return lote.passos_vermelhos("lixo\n[1]\n" + "\n".join(json.dumps(x) for x in linhas), self.CODIGO)

    def test_so_o_que_esta_a_letra_no_codigo(self) -> None:
        self.assertEqual(self.passos({"passo": "o total | certo", "ok": False}, {"passo": "a flag", "ok": False},
                                     {"passo": "a flag", "ok": False}), ["o total / certo", "a flag"])
        for linha in ({"passo": "cliente 999900000001", "ok": False}, {"passo": "flag", "ok": False}, {"passo": "a flag", "ok": True},
                      {"passo": "a flag"}, {"passo": "fim", "ok": False}, {"passo": None, "ok": False}, {"ok": False}):
            with self.subTest(linha=linha):
                self.assertEqual(self.passos(linha), [])

    def test_ate_tres(self) -> None:
        self.assertEqual(len(self.passos(*({"passo": p, "ok": False} for p in ("o total | certo", "a flag", "c", "d")))), 3)


if __name__ == "__main__":
    unittest.main()
