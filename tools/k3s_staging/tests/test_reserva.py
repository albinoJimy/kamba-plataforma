"""A reserva de `staging` (KAM-468): um de cada vez, com prazo, e so o dono liberta."""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import itertools
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, cli, jornada, reserva, reserva_cli
from k3s_staging.tests.cluster_falso import Cluster

AGORA = dt.datetime(2026, 12, 24, 15, 0, tzinfo=dt.timezone.utc)


def daqui_a(minutos: float) -> dt.datetime:
    return AGORA + dt.timedelta(minutes=minutos)


class Caso(unittest.TestCase):
    def setUp(self) -> None:
        self.cluster = Cluster()
        self.k = self.cluster.kubectl

    def medir(self, quem: str = "a", agora: dt.datetime = AGORA, **mais) -> dict:
        return reserva.reservar_medicao(self.k, quem, "carrinho", agora=agora, **mais)

    def instalar(self, agora: dt.datetime = AGORA) -> str | None:
        return reserva.tomar(self.k, reserva.INSTALACAO, "puxar", "commit", agora)[0]


class TestUmDeCadaVez(Caso):
    def test_quem_chega_segundo_nao_comeca_e_sabe_de_quem_e(self) -> None:
        self.assertTrue(self.medir("a")["ok"])
        segundo = self.medir("b")
        self.assertFalse(segundo["ok"])
        self.assertIn("medicao de a (carrinho), ate 2026-12-24T15:45:00Z", segundo["porque"])
        self.assertIsNone(self.instalar())

    def test_a_instalacao_a_decorrer_nao_deixa_medir(self) -> None:
        self.assertIsNotNone(self.instalar())
        self.assertFalse(self.medir()["ok"])

    def test_as_duas_ordens_da_corrida_na_primeira_reserva_e_nas_outras(self) -> None:
        """Os dois leram «livre»; o segundo a escrever perde, com o objecto por criar ou ja criado."""
        ordens = itertools.product((False, True), ("depois_de_ler", "antes_de_escrever"), ("medir", "instalar"))
        for ja_existe, quando, nome in ordens:
            with self.subTest(ja_existe=ja_existe, quando=quando, primeiro=nome):
                self.setUp()
                primeiro, segundo = (self.medir, self.instalar) if nome == "medir" else (self.instalar, self.medir)
                if ja_existe:
                    reserva.libertar(self.k, self.instalar(), AGORA)
                setattr(self.cluster, quando, primeiro)
                perdeu = segundo()
                self.assertFalse(perdeu["ok"] if isinstance(perdeu, dict) else perdeu)
                tipo = reserva.MEDICAO if nome == "medir" else reserva.INSTALACAO
                self.assertEqual(self.cluster.dados(reserva.NOME)["tipo"], tipo)

    def test_um_puxar_antigo_que_nao_reserva_ve_se_pelo_em_curso(self) -> None:
        self.cluster.por(reserva.REGISTO, {"staging": "em_curso", "commit": "c" * 40})
        dito = self.medir()
        self.assertFalse(dito["ok"])
        self.assertIn("instalacao a meio, do commit cccccccccccc", dito["porque"])
        self.assertFalse(reserva.activa(self.cluster.dados(reserva.NOME), AGORA))

    def test_uma_escrita_recusada_por_outra_razao_e_erro_e_nao_ocupado(self) -> None:
        self.cluster.recusa = "Error from server (Forbidden): configmaps is forbidden"
        with self.assertRaises(OSError):
            self.medir()


class TestPrazo(Caso):
    def test_caduca_sozinha(self) -> None:
        self.medir()
        self.assertIsNone(self.instalar(daqui_a(44)))
        self.assertIsNotNone(self.instalar(daqui_a(45)))

    def test_o_maximo_nao_se_ultrapassa(self) -> None:
        for minutos in (0, -1, 61):
            with self.subTest(minutos=minutos), self.assertRaises(ValueError):
                self.medir(minutos=minutos)

    def test_renovar_conta_de_agora_e_so_enquanto_e_dela(self) -> None:
        dono = self.medir()["id"]
        self.assertTrue(reserva.renovar(self.k, dono, daqui_a(40)))
        self.assertIsNone(self.instalar(daqui_a(80)))
        self.assertFalse(reserva.renovar(self.k, "outro", daqui_a(80)))
        self.assertFalse(reserva.renovar(self.k, dono, daqui_a(86)), "caducada, outro pode ter instalado")

    def test_o_que_nao_se_le_nao_bloqueia(self) -> None:
        boa = {"id": "x", "tipo": "medicao", "quem": "a", "motivo": "m", "desde": "2026-12-24T15:00:00Z",
               "ate": "2026-12-24T15:30:00Z"}
        self.assertTrue(reserva.activa(boa, AGORA))
        for nome, mudanca in {
            "sem dono": {"id": ""}, "tipo desconhecido": {"tipo": "x"}, "prazo ilegivel": {"ate": "amanha"},
            "hora no futuro": {"desde": "2026-12-24T15:03:00Z"}, "prazo acima do maximo": {"ate": "2026-12-24T16:01:00Z"},
            "caducada": {"ate": "2026-12-24T15:00:00Z"},
        }.items():
            with self.subTest(nome):
                self.assertFalse(reserva.activa(boa | mudanca, AGORA))
                self.cluster.por(reserva.NOME, boa | mudanca)
                self.assertIsNotNone(self.instalar())
        self.assertFalse(reserva.activa({}, AGORA))
        self.assertFalse(reserva.activa({c: v for c, v in boa.items() if c != "ate"}, AGORA))

    def test_nenhuma_medicao_demora_mais_do_que_a_reserva(self) -> None:
        """Os `tempo=` das medicoes, lidos do codigo: um maior do que o prazo deixava instalar a meio."""
        pasta = Path(reserva.__file__).parent
        fora = {"aplicar.py", "atendimento.py", "instalacao.py", "valores.py", "reserva.py", "reserva_cli.py"}
        tempos = [jornada.TEMPO_DO_GUIAO]
        for ficheiro in pasta.glob("*.py"):
            if ficheiro.name not in fora:
                texto = ficheiro.read_text(encoding="utf-8")
                tempos += [int(x) for x in re.findall(r"(?:tempo=|^TEMPO_S = )(\d+)", texto, re.M)]
        self.assertGreater(len(tempos), 10)
        self.assertLess(max(tempos), reserva.PRAZOS[reserva.MEDICAO] * 60)


class TestLibertar(Caso):
    def test_so_o_dono(self) -> None:
        dono = self.medir()["id"]
        self.assertFalse(reserva.libertar(self.k, "outro", AGORA))
        self.assertIsNone(self.instalar())
        self.assertTrue(reserva.libertar(self.k, dono, AGORA))
        self.assertIsNotNone(self.instalar())

    def test_caducada_diz_que_ja_nao_era_dela(self) -> None:
        dono = self.medir()["id"]
        self.assertFalse(reserva.libertar(self.k, dono, daqui_a(46)))


class TestUrgente(Caso):
    def test_tira_a_quem_mede_segura_para_a_instalacao_e_fica_escrito(self) -> None:
        dono = self.medir("ramo-a")["id"]
        urgente, _ = reserva.tomar(self.k, reserva.URGENTE, "ramo-b", "KAM-1 em baixo", AGORA)
        self.assertIsNotNone(urgente)
        self.assertFalse(self.medir("ramo-c")["ok"], "ninguem recomeca a medir antes da instalacao")
        self.assertFalse(reserva.libertar(self.k, dono, AGORA), "a medicao interrompida da por isso")
        instalacao = self.instalar(daqui_a(5))
        self.assertIsNotNone(instalacao)
        reserva.libertar(self.k, instalacao, daqui_a(20))
        self.assertTrue(self.medir("ramo-c", daqui_a(21))["ok"])
        fica = self.cluster.dados(reserva.NOME)
        self.assertEqual((fica["urgente_quem"], fica["urgente_motivo"], fica["urgente_hora"]),
                         ("ramo-b", "KAM-1 em baixo", "2026-12-24T15:00:00Z"))
        self.assertIn("medicao de ramo-a", fica["urgente_por_cima_de"])

    def test_nao_interrompe_uma_instalacao(self) -> None:
        self.instalar()
        self.assertIsNone(reserva.tomar(self.k, reserva.URGENTE, "b", "m", AGORA)[0])


class TestNoNo(Caso):
    def test_o_texto_inteiro_corre_sozinho(self) -> None:
        """Como no no: so o texto do ficheiro, a biblioteca padrao e um `kubectl` que nao existe."""
        with self.assertRaisesRegex(aplicar.Recusado, "nao se conseguiu"):
            reserva_cli.pedir([sys.executable, "-I", "-"], ["/nao/existe/kubectl"], "ver")
        falso = [sys.executable, "-c", "import sys; sys.exit(0)"]
        dito = reserva_cli.pedir([sys.executable, "-I", "-"], falso, "ver")
        self.assertEqual((dito["ok"], dito["activa"], dito["reserva"]), (True, False, {}))

    def test_as_accoes(self) -> None:
        def correr(comando, **kw):
            self.assertEqual(comando[:3], ["kubectl", "-n", "kamba-staging"])
            self.assertTrue(("input" in kw) != ("stdin" in kw), "sem entrada propria, o kubectl lia o guiao")
            return self.cluster.kubectl(*comando[3:], entrada=kw.get("input"))

        def pedir(accao, **mais):
            return reserva.no_no({"kubectl": ["kubectl"], "accao": accao, **mais}, correr)

        tida = pedir("tomar", quem="a", motivo="m")
        self.assertTrue(pedir("ver")["activa"])
        self.assertTrue(pedir("renovar", id=tida["id"], minutos=10)["ok"])
        self.assertTrue(pedir("libertar", id=tida["id"])["ok"])
        self.assertTrue(pedir("urgente", quem="a", motivo="m")["ok"])
        with self.assertRaises(ValueError):
            pedir("outra")


class TestCli(unittest.TestCase):
    ALVO = ["--ambiente", "staging", "--ssh", "no", "--chave", "chave"]

    def correr(self, comando: str, respostas: list, codigo: int = 0):
        pedidos = []

        def pedir(_transporte, _kubectl, accao, **dados):
            pedidos.append(accao)
            resposta = respostas.pop(0)
            if isinstance(resposta, Exception):
                raise resposta
            return resposta

        medido = mock.Mock(return_value=codigo)
        saida = io.StringIO()
        original = reserva_cli.durante
        with mock.patch.object(reserva_cli, "durante", lambda r, o, m: original(r, o, m, pedir)), \
                mock.patch("k3s_staging.carrinho.comando", medido), mock.patch("k3s_staging.instalacao.comando", medido), \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            saiu = cli.main([comando, *self.ALVO])
        return saiu, pedidos, medido, saida.getvalue()

    TIDA = {"ok": True, "id": "x", "ate": "h", "commit": "c1", "staging": "implantado"}

    def test_reserva_mede_e_liberta(self) -> None:
        saiu, pedidos, medido, _ = self.correr("carrinho", [self.TIDA, {"ok": True, "commit": "c1"}])
        self.assertEqual((saiu, pedidos, medido.call_count), (0, ["tomar", "libertar"], 1))

    def test_a_medicao_que_falha_liberta_na_mesma(self) -> None:
        saiu, pedidos, _, _ = self.correr("carrinho", [self.TIDA, {"ok": True, "commit": "c1"}], codigo=1)
        self.assertEqual((saiu, pedidos), (1, ["tomar", "libertar"]))

    def test_ocupado_nao_mede(self) -> None:
        saiu, pedidos, medido, dito = self.correr("carrinho", [{"ok": False, "porque": "staging esta ocupado: x"}])
        self.assertEqual((saiu, pedidos, medido.call_count), (2, ["tomar"], 0))
        self.assertIn("nao comecou, staging esta ocupado", dito)

    def test_sem_resposta_do_no_nao_mede(self) -> None:
        saiu, _, medido, _ = self.correr("carrinho", [aplicar.Recusado("x")])
        self.assertEqual((saiu, medido.call_count), (2, 0))

    def test_perder_a_reserva_ou_mudar_o_commit_nao_e_verde(self) -> None:
        for fim in ({"ok": False, "commit": "c1"}, {"ok": True, "commit": "c2"}, aplicar.Recusado("x")):
            with self.subTest(fim=fim):
                self.assertEqual(self.correr("carrinho", [self.TIDA, fim])[0], 1)

    def test_quem_mede_uma_instalacao_nao_a_trava(self) -> None:
        saiu, pedidos, medido, _ = self.correr("instalacao", [])
        self.assertEqual((saiu, pedidos, medido.call_count), (0, [], 1))

    def test_todas_as_outras_medicoes_reservam(self) -> None:
        self.assertEqual(reserva_cli.SEM_RESERVA, {"aplicar", "segredos", "atendimento", "instalacao", "reserva"})
        self.assertTrue(reserva_cli.pede_reserva(argparse.Namespace(comando="uma-nova", ssh="no")))
        self.assertFalse(reserva_cli.pede_reserva(argparse.Namespace(comando="gerar")))

    def test_a_g2_da_instalacao_nao_passa_pela_reserva(self) -> None:
        jornada_ = mock.Mock(return_value=0)
        with mock.patch.object(reserva_cli, "durante", side_effect=AssertionError), contextlib.redirect_stdout(io.StringIO()):
            aplicar.g2(Path("."), argparse.Namespace(ambiente="staging", kubeconfig="k", contexto="c"), jornada_)
        jornada_.assert_called_once()

    def test_o_comando_exige_quem_e_porque(self) -> None:
        for accao in ("urgente", "tomar", "libertar", "renovar"):
            with self.subTest(accao), contextlib.redirect_stderr(io.StringIO()) as erro:
                self.assertEqual(cli.main(["reserva", accao, *self.ALVO]), 2)
                self.assertIn("falta --", erro.getvalue())


if __name__ == "__main__":
    unittest.main()
