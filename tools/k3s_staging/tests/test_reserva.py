"""A reserva de `staging` (KAM-468): um de cada vez, com prazo, e so o dono liberta."""

from __future__ import annotations

import argparse
import ast
import contextlib
import datetime as dt
import io
import itertools
import re
import subprocess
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

    def instalar(self, agora: dt.datetime = AGORA, commit: str = "c" * 40) -> str | None:
        return reserva.tomar(self.k, reserva.INSTALACAO, "puxar", "commit", agora, commit=commit)[0]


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

    def test_se_o_que_esta_instalado_nao_se_le_a_reserva_nao_fica(self) -> None:
        def sem_registo(*args, **mais):
            return Cluster._r(124) if args[:3] == ("get", "configmap", reserva.REGISTO) else self.cluster.kubectl(*args, **mais)

        with self.assertRaises(OSError):
            reserva.reservar_medicao(sem_registo, "a", "m", agora=AGORA)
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
        self.assertTrue(reserva.activa(boa | {"desde": "2026-12-24T15:01:00Z"}, AGORA), "um minuto de folga entre relogios")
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
        urgente, _ = reserva.tomar(self.k, reserva.URGENTE, "ramo-b", "KAM-1 em baixo", AGORA, commit="c" * 12)
        self.assertIsNotNone(urgente)
        self.assertFalse(self.medir("ramo-c")["ok"], "ninguem recomeca a medir antes da instalacao")
        self.assertFalse(reserva.libertar(self.k, dono, AGORA), "a medicao interrompida da por isso")
        self.assertIsNone(self.instalar(daqui_a(4), "a" * 40), "a release anterior nao gasta a urgente")
        instalacao = self.instalar(daqui_a(5))
        self.assertIsNotNone(instalacao)
        reserva.libertar(self.k, instalacao, daqui_a(20))
        self.assertTrue(self.medir("ramo-c", daqui_a(21))["ok"])
        fica = self.cluster.dados(reserva.NOME)
        self.assertEqual((fica["urgente_quem"], fica["urgente_motivo"], fica["urgente_hora"]),
                         ("ramo-b", "KAM-1 em baixo", "2026-12-24T15:00:00Z"))
        self.assertIn("medicao de ramo-a", fica["urgente_por_cima_de"])

    def test_sem_a_correccao_a_urgente_caduca(self) -> None:
        reserva.tomar(self.k, reserva.URGENTE, "b", "m", AGORA, commit="c" * 12)
        self.assertIsNotNone(self.instalar(daqui_a(30), "a" * 40))

    def test_nao_interrompe_uma_instalacao(self) -> None:
        self.instalar()
        self.assertIsNone(reserva.tomar(self.k, reserva.URGENTE, "b", "m", AGORA)[0])


class TestNoNo(Caso):
    def test_o_texto_inteiro_corre_sozinho(self) -> None:
        """Como no no: so o texto do ficheiro, a biblioteca padrao e um `kubectl` que nao existe."""
        with self.assertRaisesRegex(aplicar.Recusado, "nao se conseguiu"):
            reserva_cli.pedir([sys.executable, "-I", "-"], ["/nao/existe/kubectl"], "ver")
        falso = [sys.executable, "-c", "import sys; print('{\"items\": []}' if 'deployments' in sys.argv else '')"]
        dito = reserva_cli.pedir([sys.executable, "-I", "-"], falso, "ver")
        self.assertEqual((dito["ok"], dito["activa"], dito["reserva"]), (True, False, {}))

    def test_so_uma_resposta_de_um_no_que_saiu_bem_conta(self) -> None:
        linha = reserva_cli.MARCA + '{"ok": true}\n'
        for codigo, saida in ((1, linha), (0, linha * 2), (0, ""), (255, "")):
            with self.subTest(codigo=codigo, saida=saida), self.assertRaises(aplicar.Recusado):
                reserva_cli.pedir(["x"], [], "ver", correr=lambda *a, **k: Cluster._r(codigo, saida))
        self.assertTrue(reserva_cli.pedir(["x"], [], "ver", correr=lambda *a, **k: Cluster._r(0, "ruido\n" + linha))["ok"])

    def test_nada_do_que_vai_ao_no_pede_mais_do_que_o_python_3_8(self) -> None:
        """O no tem Python 3.8. Os erros que passaram na revisao eram de execucao, e nao de sintaxe: um `|=` entre
        dicionarios e um `collections.abc.Callable[...]`. Correu-se tambem num 3.8 verdadeiro (evidencia §2)."""
        arvore = ast.parse(Path(reserva.__file__).read_text(encoding="utf-8"), feature_version=(3, 8))
        anotacoes = {id(n) for f in ast.walk(arvore) for a in ("annotation", "returns") if getattr(f, a, None)
                     for n in ast.walk(getattr(f, a))}
        for no in ast.walk(arvore):
            if id(no) in anotacoes:
                continue
            self.assertFalse(isinstance(no, (ast.BinOp, ast.AugAssign)) and isinstance(no.op, ast.BitOr), ast.dump(no)[:200])
            self.assertFalse(isinstance(no, ast.ImportFrom) and no.module == "collections.abc")
            self.assertFalse(isinstance(no, ast.Attribute) and no.attr in ("removeprefix", "removesuffix"))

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
        self.assertEqual(pedir("conferir", id=tida["id"]), {"ok": True, "instalado": tida["instalado"]})
        self.assertFalse(pedir("conferir", id="outro")["ok"])
        self.cluster.imagens["com"] = "com@sha256:2"
        self.assertNotEqual(pedir("libertar", id=tida["id"])["instalado"], tida["instalado"], "um deploy a mao ve-se")
        self.assertFalse(pedir("renovar", id=tida["id"])["ok"])
        self.assertTrue(pedir("urgente", quem="a", motivo="m", commit="c" * 12)["ok"])
        self.assertEqual(pedir("tomar", quem="a", motivo="m", id="meu")["ok"], False)

    def test_o_kubectl_que_nao_responde_e_erro_do_cluster(self) -> None:
        def correr(comando, **_kw):
            raise subprocess.TimeoutExpired(comando, 40)

        with self.assertRaises(OSError):
            reserva.no_no({"kubectl": ["kubectl"], "accao": "ver"}, correr)

    def test_accao_desconhecida(self) -> None:
        def pedir(accao):
            return reserva.no_no({"kubectl": ["kubectl"], "accao": accao})

        with self.assertRaises(ValueError):
            pedir("outra")


class TestCli(unittest.TestCase):
    ALVO = ["--ambiente", "staging", "--ssh", "no", "--chave", "chave"]

    def correr(self, comando: str, respostas: list, codigo: int = 0, *mais: str):
        pedidos = []

        def pedir(_transporte, _kubectl, accao, **dados):
            pedidos.append(accao)
            self.ids.append(dados.get("id"))
            resposta = respostas.pop(0)
            if isinstance(resposta, Exception):
                raise resposta
            return resposta

        self.ids = []
        medido = mock.Mock(**({"side_effect": codigo} if isinstance(codigo, type) else {"return_value": codigo}))
        saida = io.StringIO()
        original = reserva_cli.durante
        with mock.patch.object(reserva_cli, "durante", lambda r, o, m: original(r, o, m, pedir)), \
                mock.patch("k3s_staging.carrinho.comando", medido), mock.patch("k3s_staging.instalacao.comando", medido), \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            saiu = cli.main([comando, *self.ALVO, *mais])
        return saiu, pedidos, medido, saida.getvalue()

    TIDA = {"ok": True, "id": "x", "ate": "h", "instalado": {"commit": "c1", "staging": "implantado", "imagens": "i"}}
    FIM = {"ok": True, "instalado": dict(TIDA["instalado"])}

    def test_reserva_mede_e_liberta(self) -> None:
        saiu, pedidos, medido, _ = self.correr("carrinho", [self.TIDA, self.FIM])
        self.assertEqual((saiu, pedidos, medido.call_count), (0, ["tomar", "libertar"], 1))

    def test_a_medicao_que_falha_liberta_na_mesma(self) -> None:
        saiu, pedidos, _, _ = self.correr("carrinho", [self.TIDA, self.FIM], codigo=1)
        self.assertEqual((saiu, pedidos), (1, ["tomar", "libertar"]))

    def test_ocupado_nao_mede(self) -> None:
        saiu, pedidos, medido, dito = self.correr("carrinho", [{"ok": False, "porque": "staging esta ocupado: x"}])
        self.assertEqual((saiu, pedidos, medido.call_count), (2, ["tomar"], 0))
        self.assertIn("nao comecou, staging esta ocupado", dito)

    def test_sem_resposta_do_no_nao_mede(self) -> None:
        """A resposta pode ter-se perdido com `staging` ja reservado: devolve-se pelo mesmo id."""
        for ultimo in ({"ok": True}, aplicar.Recusado("y")):
            with self.subTest(ultimo=ultimo):
                saiu, pedidos, medido, _ = self.correr("carrinho", [aplicar.Recusado("x"), ultimo])
                self.assertEqual((saiu, pedidos, medido.call_count), (2, ["tomar", "libertar"], 0))
                self.assertEqual(self.ids[0], self.ids[1])

    def test_sem_ver_o_fim_nao_liberta(self) -> None:
        """O guiao pode continuar vivo no no: libertar deixava instalar por cima dele."""
        for codigo in (124, 255):
            with self.subTest(codigo=codigo):
                saiu, pedidos, _, dito = self.correr("carrinho", [self.TIDA], codigo)
                self.assertEqual((saiu, pedidos), (codigo, ["tomar"]))
                self.assertIn("fica reservado ate h", dito)
        with self.assertRaises(KeyboardInterrupt):
            self.correr("carrinho", [self.TIDA], KeyboardInterrupt)

    def test_dentro_de_uma_reserva_que_ja_se_tem_renova_e_nao_liberta(self) -> None:
        saiu, pedidos, _, _ = self.correr("carrinho", [self.TIDA, self.FIM], 0, "--reserva", "meu")
        self.assertEqual((saiu, pedidos, self.ids), (0, ["renovar", "conferir"], ["meu", "meu"]))

    def test_perder_a_reserva_ou_mudar_o_commit_nao_e_verde(self) -> None:
        for fim in (self.FIM | {"ok": False}, {"ok": True, "instalado": self.FIM["instalado"] | {"imagens": "j"}}, aplicar.Recusado("x")):
            with self.subTest(fim=fim):
                self.assertEqual(self.correr("carrinho", [self.TIDA, fim])[0], 1)

    def test_quem_mede_uma_instalacao_nao_a_trava(self) -> None:
        saiu, pedidos, medido, _ = self.correr("instalacao", [])
        self.assertEqual((saiu, pedidos, medido.call_count), (0, [], 1))

    def test_todas_as_outras_medicoes_reservam(self) -> None:
        self.assertEqual(reserva_cli.SEM_RESERVA, {"aplicar", "segredos", "atendimento", "instalacao", "reserva", "lote",
                                                   "valores-de-prod"})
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
        with contextlib.redirect_stderr(io.StringIO()) as erro:
            self.assertEqual(cli.main(["reserva", "urgente", *self.ALVO, "--quem", "a", "--motivo", "m", "--commit", "main"]), 2)
        self.assertIn("hexadecimais", erro.getvalue())


if __name__ == "__main__":
    unittest.main()
