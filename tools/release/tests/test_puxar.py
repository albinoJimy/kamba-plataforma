"""O *job* que puxa (KAM-328): a atestação, as assinaturas antes de escrever, a guarda e o alerta.

Sem rede nem cluster: o `cosign`, o `kubectl` e o `python -m release` da árvore passam por
um duplo que **lê o comando** (a identidade, o digest, as opções), e a guarda do *smoke* é
a verdadeira, sobre esta árvore — é ela que aborta sem as listas de produção.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
import http.server
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, reserva, yaml_estrito
from k3s_staging.tests.cluster_falso import Cluster
from release import cli, puxar
from release import staging as release_staging
from release.tests.apoio import COMMIT, RAIZ, digest, lock_com

REFERENCIA = "ghcr.io/dono/kamba/release"
IDENTIDADE = "https://github.com/dono/repo/.github/workflows/release.yaml@refs/heads/main"
OUTRA = "https://github.com/outro/repo/.github/workflows/x.yaml@refs/heads/main"
EMISSOR = "https://token.actions.githubusercontent.com"
D = digest("c")
LOCK = lock_com(gwy=("a", "build"), postgres=("b", "terceiros"))
IMAGENS = {"services/gwy/Dockerfile": LOCK.servicos["gwy"].imagem,
           "db/Dockerfile": "registo.exemplo/db@" + digest("d")}
AGORA = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


def predicado(**mudancas) -> dict:
    return {"formato": 1, "commit": COMMIT, "corrida": 7, "lock": json.loads(LOCK.como_json()),
            "imagens": dict(IMAGENS)} | mudancas


def envelope(predicado_: object, sha: str = D.removeprefix("sha256:"), tipo: str = puxar.TIPO) -> str:
    declaracao = {"_type": "https://in-toto.io/Statement/v0.1", "predicateType": tipo,
                  "subject": [{"name": REFERENCIA, "digest": {"sha256": sha}}], "predicate": predicado_}
    return json.dumps({"payloadType": "application/vnd.in-toto+json", "signatures": [{"sig": "x"}],
                       "payload": base64.b64encode(json.dumps(declaracao).encode()).decode()})


class Mundo:
    """O registo, o cluster e a árvore da release, como os comandos os veem."""

    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.atestacoes = [envelope(predicado())]
        #: Quem assinou o quê: tudo a identidade do *workflow*, salvo o que o ensaio mudar.
        self.assinou: dict[str, str] = {}
        #: O `data` do ConfigMap `kamba-release`; `None` = ainda nao existe.
        self.registo: dict | None = None
        #: O `data` que o *job* tinha gravado quando o `release staging` arrancou.
        self.no_staging: dict | None = None
        self.gravados: list[dict] = []
        #: O ConfigMap da reserva (KAM-468), e o que ele dizia quando o `release staging` arrancou.
        self.reservas = Cluster()
        self.reserva_no_staging: dict | None = None
        self.atestacao_rc = 0
        self.staging = ("implantado", 0)
        self.pedidos: list[list[str]] = []
        self.ambientes: list[dict | None] = []
        self.extraidas: list[str] = []
        self.alertas: list[tuple[str, bytes]] = []
        self.alerta_falha = False
        self.grava = 0

    def identidade(self, comando: list[str]) -> str:
        return comando[comando.index("--certificate-identity") + 1]

    def correr(self, comando: list[str], entrada=None, ambiente=None, pasta=None):
        self.pedidos.append(list(comando))
        self.ambientes.append(ambiente)
        if comando[:2] == ["cosign", "verify-attestation"]:
            # Atestado pela identidade do *workflow*, sobre a etiqueta, com o emissor das Actions.
            certo = (self.identidade(comando) == self.assinou.get("atestacao", IDENTIDADE)
                     and comando[-1] == f"{REFERENCIA}:staging" and EMISSOR in comando)
            if not certo:
                return self._r(1, "", "no matching attestations")
            return self._r(self.atestacao_rc, "\n".join(self.atestacoes), "erro" if self.atestacao_rc else "")
        if comando[:2] == ["cosign", "verify"]:
            ref = comando[-1]
            certo = self.identidade(comando) == self.assinou.get(ref, IDENTIDADE) and EMISSOR in comando
            return self._r(0) if certo else self._r(1, "", "no matching signatures")
        if comando[0] == "kubectl":
            args = comando[comando.index("-n") + 2:]
            if args[:3] == ["get", "configmap", puxar.REGISTO]:
                return self._r(0, json.dumps({"data": self.registo}) if self.registo is not None else "")
            if reserva.NOME in args or args[0] == "create":
                return self.reservas.kubectl(*args, entrada=entrada)
            if args[0] == "apply":
                self.gravado = json.loads(entrada)
                self.gravados.append(self.gravado)
                if not self.grava:
                    self.registo = dict(self.gravado["data"])
                return self._r(self.grava)
        if comando[1:4] == ["-m", "release", "--root"]:
            arvore, resto = comando[4], comando[5:]
            assert ambiente["PYTHONPATH"] == str(Path(arvore) / "tools")
            if resto[0] == "staging":
                self.no_staging = dict(self.registo or {})
                self.reserva_no_staging = self.reservas.dados(reserva.NOME)
                estado, codigo = self.staging
                return self._r(codigo, "  - registo\n" + json.dumps({"estado": estado, "registo": []}))
            if resto[0] == "smoke-guarda":
                # A guarda verdadeira, sobre esta árvore.
                saida = io.StringIO()
                with contextlib.redirect_stdout(saida):
                    codigo = cli.main(["--root", str(RAIZ), *resto])
                return self._r(codigo, saida.getvalue())
        raise AssertionError(f"pedido inesperado: {comando}")

    def extrair(self, referencia: str, destino: Path) -> Path:
        self.extraidas.append(referencia)
        (destino / "kamba" / "tools").mkdir(parents=True)
        # O `env.yaml` de staging da árvore, de onde a guarda tira o par (KAM-344).
        env = destino / "kamba" / "infra" / "envs" / "staging"
        env.mkdir(parents=True)
        shutil.copyfile(RAIZ / "infra" / "envs" / "staging" / "env.yaml", env / "env.yaml")
        return destino / "kamba"

    def alertar(self, url: str, corpo: bytes) -> None:
        if self.alerta_falha:
            raise OSError("ligacao recusada")
        self.alertas.append((url, corpo))

    @staticmethod
    def _r(codigo: int, saida: str = "", erro: str = "") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], codigo, saida, erro)

    def escritas(self) -> list[list[str]]:
        """Tudo o que muda alguma coisa fora deste processo."""
        return [p for p in self.pedidos if (p[0] == "kubectl" and "get" not in p) or p[1:3] == ["-m", "release"]]


class Ensaio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.mundo = Mundo(Path(pasta.name))

    def puxar(self) -> tuple[int, str]:
        opcoes = mock.Mock(referencia=REFERENCIA, identidade=IDENTIDADE, emissor=EMISSOR)
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = puxar.puxar(opcoes, self.mundo.correr, self.mundo.extrair, self.mundo.alertar, lambda: AGORA)
        return codigo, saida.getvalue()

    def nada_escrito(self, codigo: int, saida: str) -> None:
        self.assertEqual(codigo, 1, saida)
        self.assertIn("RECUSADO", saida)
        self.assertEqual((self.mundo.escritas(), self.mundo.extraidas, self.mundo.alertas), ([], [], []))


class TestCaminho(Ensaio):
    def test_release_valida_implanta_grava_e_para_antes_do_gate_16(self):
        codigo, saida = self.puxar()
        # Nunca 0 depois de implantar: a guarda aborta, e o gate 16 nao corre.
        self.assertEqual(codigo, 1, saida)
        self.assertEqual(self.mundo.extraidas, [f"{REFERENCIA}@{D}"])
        self.assertEqual(self.mundo.gravado["data"], {
            "digest": D, "corrida": "7", "commit": COMMIT, "staging": "implantado", "smoke": "abortado",
            "hora": "2026-12-10T12:00:00Z",
        })
        self.assertEqual(self.mundo.gravado["metadata"], {"name": "kamba-release", "namespace": "kamba-staging"})
        self.assertIn("ABORTADO", saida)
        self.assertEqual(self.mundo.alertas, [])

    def test_a_guarda_recebe_o_par_de_segredos_do_env_yaml_da_arvore(self):
        """KAM-344: o projecto e a configuracao que o `env.yaml` de staging declara."""
        self.puxar()
        (guarda,) = [p for p in self.mundo.pedidos if "smoke-guarda" in p]
        self.assertEqual(guarda[guarda.index("--projecto") + 1], "kamba")
        self.assertEqual(guarda[guarda.index("--configuracao") + 1], "stg")

    def test_a_guarda_abortada_nunca_e_verde_e_nada_corre_depois(self):
        """O teste negativo do criterio 6: depois da guarda so se grava o desfecho e se liberta a reserva (KAM-468)."""
        self.puxar()
        pedidos = self.mundo.pedidos
        guarda = next(i for i, p in enumerate(pedidos) if "smoke-guarda" in p)
        depois = pedidos[guarda + 1:]
        self.assertTrue(all(reserva.NOME in p for p in depois[1:]))
        self.assertEqual(len([p for p in depois if "get" not in p]), 2)
        self.assertEqual(depois[0][0], "kubectl")
        self.assertIn("apply", depois[0])
        self.assertNotIn("verde", json.dumps(self.mundo.gravado))
        self.assertFalse([p for p in pedidos if "aprovacao" in p or "ci-16" in " ".join(p)])

    def test_a_guarda_que_passasse_ainda_nao_e_verde(self):
        correr = self.mundo.correr

        def guarda_passa(comando, **opcoes):
            if "smoke-guarda" in comando:
                return Mundo._r(0, "guarda: o alvo em staging nao e producao")
            return correr(comando, **opcoes)

        self.mundo.correr = guarda_passa
        codigo, _ = self.puxar()
        self.assertEqual((codigo, self.mundo.gravado["data"]["smoke"]), (1, "inconclusivo"))

    def test_o_staging_corre_da_arvore_da_release_com_as_imagens_dela(self):
        self.puxar()
        (staging,) = [p for p in self.mundo.pedidos if p[1:3] == ["-m", "release"] and p[5] == "staging"]
        arvore = Path(staging[staging.index("--root") + 1])
        self.assertEqual(arvore.name, "kamba")
        for opcao in ("--sem-objectos-do-cluster", "--kubeconfig", "--contexto", "--imagens"):
            self.assertIn(opcao, staging)
        self.assertEqual(staging[staging.index("--ambiente") + 1], "staging")

    def test_o_staging_do_puxar_corre_o_g2(self):
        # KAM-351: o G2 pedia o `ssh` do no, que o `release staging` do `puxar` nao tem, e a instalacao
        # automatica dizia «G2 nao correu» em cada release. Com os argumentos que o `puxar` passa de facto,
        # o G2 tem de chamar a jornada, com o `kubectl` do `aplicar`.
        self.puxar()
        (staging,) = [p for p in self.mundo.pedidos if p[1:3] == ["-m", "release"] and p[5] == "staging"]
        analisador = argparse.ArgumentParser()
        release_staging.argumentos(analisador)
        opcoes = analisador.parse_args(staging[6:])
        vistos = []
        with contextlib.redirect_stdout(io.StringIO()):
            aplicar.g2(RAIZ, opcoes, correr_jornada=lambda _r, o: vistos.append(o) or 0)
        self.assertEqual([(o.kubeconfig, o.contexto) for o in vistos], [(opcoes.kubeconfig, opcoes.contexto)])

    def test_o_mesmo_digest_sai_0_sem_escrever_nada(self):
        self.mundo.registo = {"digest": D, "corrida": "7", "staging": "implantado"}
        codigo, saida = self.puxar()
        self.assertEqual(codigo, 0, saida)
        self.assertEqual((self.mundo.escritas(), self.mundo.extraidas), ([], []))
        self.assertFalse([p for p in self.mundo.pedidos if p[:2] == ["cosign", "verify"]])

    def test_outro_digest_no_registo_implanta(self):
        self.mundo.registo = {"digest": digest("e"), "corrida": "6", "staging": "revertido"}
        self.puxar()
        self.assertEqual(self.mundo.extraidas, [f"{REFERENCIA}@{D}"])


class TestFrescura(Ensaio):
    """Achado 2 da revisao: a etiqueta movida para um *runner* antigo, assinado, nao se implanta."""

    def test_uma_corrida_mais_nova_implanta(self):
        self.mundo.registo = {"digest": digest("e"), "corrida": "6", "staging": "implantado"}
        self.puxar()
        self.assertEqual(self.mundo.extraidas, [f"{REFERENCIA}@{D}"])
        self.assertEqual(self.mundo.gravado["data"]["corrida"], "7")

    def test_negativo_uma_corrida_antiga_ou_igual_recusa_sem_escrever(self):
        for gravada in ("7", "9"):
            with self.subTest(gravada):
                self.setUp()
                self.mundo.registo = {"digest": digest("e"), "corrida": gravada, "staging": "implantado"}
                codigo, saida = self.puxar()
                self.nada_escrito(codigo, saida)
                self.assertIn("runner antigo", saida)
                self.assertFalse([p for p in self.mundo.pedidos if p[:2] == ["cosign", "verify"]])

    def test_uma_corrida_gravada_ilegivel_e_erro(self):
        self.mundo.registo = {"digest": digest("e"), "corrida": "sete", "staging": "implantado"}
        codigo, _ = self.puxar()
        self.assertEqual((codigo, self.mundo.escritas()), (2, []))


class TestInterrupcao(Ensaio):
    """Achado 3 da revisao: o Pod que morre a meio deixa `em_curso`, e a corrida seguinte alerta."""

    def test_em_curso_grava_se_antes_da_primeira_escrita_do_staging(self):
        self.puxar()
        self.assertEqual(self.mundo.no_staging, {
            "digest": D, "corrida": "7", "commit": COMMIT, "staging": "em_curso", "smoke": "nao_correu",
            "hora": "2026-12-10T12:00:00Z",
        })
        pedidos = self.mundo.pedidos
        em_curso = next(i for i, p in enumerate(pedidos) if p[0] == "kubectl" and "apply" in p)
        verificacoes = [i for i, p in enumerate(pedidos) if p[:2] == ["cosign", "verify"]]
        staging = next(i for i, p in enumerate(pedidos) if p[1:3] == ["-m", "release"])
        self.assertLess(max(verificacoes), em_curso)
        self.assertLess(em_curso, staging)
        self.assertEqual(self.mundo.gravado["data"]["staging"], "implantado")

    def test_em_curso_que_nao_se_grava_nao_implanta(self):
        self.mundo.grava = 1
        codigo, _ = self.puxar()
        self.assertEqual(codigo, 2)
        self.assertFalse([p for p in self.mundo.pedidos if p[1:3] == ["-m", "release"]])

    def test_a_corrida_seguinte_que_encontra_em_curso_alerta_e_nao_repete(self):
        # A primeira morreu no `release staging`: fica o que ela gravou antes.
        self.puxar()
        deixado = self.mundo.no_staging
        for atestada in (D, digest("f")):
            with self.subTest(atestada):
                self.setUp()
                self.mundo.registo = dict(deixado)
                self.mundo.atestacoes = [envelope(predicado(corrida=8), sha=atestada.removeprefix("sha256:"))]
                codigo, saida = self.puxar()
                self.assertEqual(codigo, 1, saida)
                self.assertEqual((self.mundo.extraidas, [p for p in self.mundo.pedidos if p[1:3] == ["-m", "release"]]),
                                 ([], []))
                self.assertFalse([p for p in self.mundo.pedidos if p[:2] == ["cosign", "verify"]])
                ((_, corpo),) = self.mundo.alertas
                (alerta,) = json.loads(corpo)
                self.assertEqual(alerta["labels"]["alertname"], "reversao_falhou")
                self.assertEqual(alerta["annotations"]["digest"], D)
                self.assertIn("em_curso", alerta["annotations"]["causa"])
                self.assertEqual(self.mundo.gravado["data"]["staging"], "interrompida")
                # E a seguinte, com o mesmo D, ja nao alerta outra vez.
                if atestada == D:
                    self.mundo.alertas.clear()
                    self.assertEqual(self.puxar()[0], 0)
                    self.assertEqual(self.mundo.alertas, [])

    def test_em_curso_com_o_alerta_que_nao_chega_sai_2_e_fica_em_curso(self):
        self.mundo.registo = {"digest": D, "corrida": "7", "commit": COMMIT, "staging": "em_curso"}
        self.mundo.alerta_falha = True
        codigo, _ = self.puxar()
        self.assertEqual((codigo, self.mundo.escritas(), self.mundo.registo["staging"]), (2, [], "em_curso"))

    def test_cada_imagem_e_verificada_uma_vez_pela_identidade_e_pelo_digest(self):
        self.puxar()
        verificadas = [p[-1] for p in self.mundo.pedidos if p[:2] == ["cosign", "verify"]]
        self.assertEqual(sorted(verificadas), sorted(set(IMAGENS.values())))
        for p in (p for p in self.mundo.pedidos if p[0] == "cosign"):
            self.assertEqual(self.mundo.identidade(p), IDENTIDADE)


class TestAssinaturas(Ensaio):
    def test_negativo_imagem_assinada_por_outra_identidade_nao_escreve_nada(self):
        """O teste negativo do criterio 5: uma imagem de outra identidade nao se implanta."""
        for ref in sorted(set(IMAGENS.values())):
            with self.subTest(ref):
                self.setUp()
                self.mundo.assinou[ref] = OUTRA
                codigo, saida = self.puxar()
                self.nada_escrito(codigo, saida)
                self.assertIn(ref, saida)

    def test_negativo_atestacao_de_outra_identidade_nao_le_nem_escreve(self):
        self.mundo.assinou["atestacao"] = OUTRA
        codigo, saida = self.puxar()
        self.nada_escrito(codigo, saida)
        self.assertFalse([p for p in self.mundo.pedidos if p[0] == "kubectl"])

    def test_uma_imagem_so_do_lock_tambem_se_verifica(self):
        so_do_lock = lock_com(gwy=("a", "build"), agr=("f", "build"))
        self.mundo.atestacoes = [envelope(predicado(lock=json.loads(so_do_lock.como_json())))]
        self.mundo.assinou[so_do_lock.servicos["agr"].imagem] = OUTRA
        self.nada_escrito(*self.puxar())

    def test_negativo_atestacao_com_codigo_de_erro_recusa_mesmo_com_saida_valida(self):
        """Achado 8: o codigo de saida do `verify-attestation` decide, e nao so o que imprimiu."""
        self.mundo.atestacao_rc = 1
        codigo, saida = self.puxar()
        self.nada_escrito(codigo, saida)
        self.assertFalse([p for p in self.mundo.pedidos if p[0] == "kubectl"])

    def test_cosign_ausente_e_erro_e_nao_recusa_calada(self):
        self.mundo.correr = lambda comando, **_: Mundo._r(127, "", "cosign: binario ausente")
        codigo, _ = self.puxar()
        self.assertEqual(codigo, 2)


class TestReleaseJson(Ensaio):
    def test_um_release_json_que_nao_serve_recusa_antes_do_cluster(self):
        maus = {
            "formato": predicado(formato=2),
            "commit curto": predicado(commit="abc"),
            "imagem por etiqueta": predicado(imagens={"db/Dockerfile": "registo/db:1"}),
            "sem imagens": predicado(imagens={}),
            "lock invalido": predicado(lock={"formato": 1, "commit": COMMIT, "servicos": {}}),
            "lock de outro commit": predicado(commit="f" * 40),
            "sem corrida": {k: v for k, v in predicado().items() if k != "corrida"},
            "corrida zero": predicado(corrida=0),
            "corrida em texto": predicado(corrida="7"),
            "corrida booleana": predicado(corrida=True),
            "nao e um mapa": [],
        }
        for nome, mau in maus.items():
            with self.subTest(nome):
                self.setUp()
                self.mundo.atestacoes = [envelope(mau)]
                self.nada_escrito(*self.puxar())
                self.assertFalse([p for p in self.mundo.pedidos if p[0] == "kubectl"])

    def test_envelopes_que_nao_servem(self):
        maus = {
            "outro tipo": [envelope(predicado(), tipo="https://slsa.dev/provenance/v1")],
            "digest curto": [envelope(predicado(), sha="abc")],
            "payload ilegivel": [json.dumps({"payload": "%%%"})],
            "nenhum": [],
            "dois que divergem": [envelope(predicado()), envelope(predicado(), sha="e" * 64)],
        }
        for nome, linhas in maus.items():
            with self.subTest(nome):
                self.setUp()
                self.mundo.atestacoes = linhas
                self.nada_escrito(*self.puxar())

    def test_a_mesma_atestacao_duas_vezes_serve(self):
        self.mundo.atestacoes = [envelope(predicado())] * 2
        self.puxar()
        self.assertEqual(self.mundo.extraidas, [f"{REFERENCIA}@{D}"])


class TestDesfecho(Ensaio):
    def test_reversao_falhou_emite_o_alerta(self):
        self.mundo.staging = ("reversao_falhou", 1)
        codigo, saida = self.puxar()
        self.assertEqual(codigo, 1, saida)
        ((url, corpo),) = self.mundo.alertas
        self.assertEqual(url, "http://alertmanager.kamba-staging.svc.cluster.local:9093/api/v2/alerts")
        (alerta,) = json.loads(corpo)
        self.assertEqual(alerta["labels"]["alertname"], "reversao_falhou")
        self.assertEqual(alerta["labels"]["severity"], "P1")
        self.assertEqual(alerta["annotations"]["digest"], D)
        self.assertTrue(alerta["annotations"]["runbook_url"].endswith("docs/runbooks/deploy-e-reversao.md"))
        self.assertEqual((alerta["startsAt"], alerta["endsAt"]), ("2026-12-10T12:00:00Z", "2026-12-11T12:00:00Z"))
        # Sem deploy, a guarda nao corre.
        self.assertEqual(self.mundo.gravado["data"]["smoke"], "nao_correu")
        self.assertFalse([p for p in self.mundo.pedidos if "smoke-guarda" in p])

    def test_o_alerta_que_nao_chega_sai_2_e_o_desfecho_grava_se(self):
        self.mundo.staging = ("reversao_falhou", 1)
        self.mundo.alerta_falha = True
        codigo, saida = self.puxar()
        self.assertEqual(codigo, 2)
        self.assertIn("reversao_falhou", saida)
        self.assertEqual(self.mundo.gravado["data"]["staging"], "reversao_falhou")

    def test_so_a_reversao_que_falhou_alerta(self):
        for estado in ("implantado", "revertido", "falhou_antes_dos_servicos"):
            with self.subTest(estado):
                self.setUp()
                self.mundo.staging = (estado, 0 if estado == "implantado" else 1)
                self.puxar()
                self.assertEqual(self.mundo.alertas, [])
                self.assertEqual(self.mundo.gravado["data"]["staging"], estado)

    def test_o_desfecho_que_nao_se_grava_sai_2(self):
        self.mundo.grava = 1
        self.assertEqual(self.puxar()[0], 2)

    def test_o_estado_do_staging(self):
        def r(codigo, saida):
            return subprocess.CompletedProcess([], codigo, saida, "")

        casos = [
            (r(0, 'x\n{"estado": "implantado"}\n'), "implantado"),
            (r(1, '{"estado": "revertido"}'), "revertido"),
            (r(1, '{"estado": "implantado"}'), "erro"),
            (r(2, ""), "recusado"),
            (r(1, "rebentou"), "erro"),
            (r(0, '{"estado": "verde"}'), "erro"),
        ]
        for resultado, esperado in casos:
            with self.subTest(resultado.stdout):
                self.assertEqual(puxar.estado_do_staging(resultado), esperado)


class TestKubeconfig(unittest.TestCase):
    def test_aponta_a_api_de_dentro_e_nao_copia_o_token(self):
        with tempfile.TemporaryDirectory() as temporaria:
            pasta = Path(temporaria)
            conta = pasta / "conta"
            conta.mkdir()
            token = "eyJ" + "x" * 40
            (conta / "token").write_text(token, encoding="utf-8")
            texto = puxar.kubeconfig(pasta, conta).read_text(encoding="utf-8")
        self.assertNotIn(token, texto)
        dados = json.loads(texto)
        self.assertEqual(dados["clusters"][0]["cluster"], {
            "server": "https://kubernetes.default.svc", "certificate-authority": str(conta / "ca.crt"),
        })
        self.assertEqual(dados["users"][0]["user"], {"tokenFile": str(conta / "token")})
        self.assertEqual(dados["current-context"], puxar.CONTEXTO)


class TestExtrair(unittest.TestCase):
    def tar(self, *membros: tuple[str, bytes]) -> bytes:
        corpo = io.BytesIO()
        with tarfile.open(fileobj=corpo, mode="w") as arquivo:
            for nome, dados in membros:
                info = tarfile.TarInfo(nome)
                info.size = len(dados)
                arquivo.addfile(info, io.BytesIO(dados))
        return corpo.getvalue()

    def extrair(self, conteudo: bytes, codigo: int = 0) -> Path:
        processo = mock.MagicMock()
        processo.__enter__.return_value = processo
        processo.__exit__.return_value = False
        processo.stdout = io.BytesIO(conteudo)
        processo.returncode = codigo
        destino = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with mock.patch.object(puxar.subprocess, "Popen", return_value=processo) as popen:
            arvore = puxar.extrair(f"{REFERENCIA}@{D}", destino)
        self.assertEqual(popen.call_args.args[0], ["crane", "export", f"{REFERENCIA}@{D}", "-"])
        return arvore

    def test_so_a_pasta_kamba(self):
        arvore = self.extrair(self.tar(("kamba/tools/release/x.py", b"x"), ("usr/bin/outra", b"y"),
                                       ("./kamba/infra/a.yaml", b"z")))
        self.assertEqual((arvore / "tools/release/x.py").read_bytes(), b"x")
        self.assertTrue((arvore / "infra/a.yaml").is_file())
        self.assertFalse((arvore.parent / "usr").exists())

    def test_um_caminho_para_fora_rebenta(self):
        with self.assertRaises(tarfile.TarError):
            self.extrair(self.tar(("kamba/tools/release/x.py", b"x"), ("kamba/../../fuga", b"y")))

    def test_o_crane_que_falha_e_uma_arvore_sem_o_release(self):
        with self.assertRaises(OSError):
            self.extrair(self.tar(("kamba/tools/release/x.py", b"x")), codigo=1)
        with self.assertRaises(OSError):
            self.extrair(self.tar(("kamba/outra/x.py", b"x")))


class TestAlertar(unittest.TestCase):
    def servidor(self, estado: int) -> tuple[str, list]:
        recebidos: list = []

        class Pedido(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 — o nome e o do `http.server`
                corpo = self.rfile.read(int(self.headers["Content-Length"]))
                recebidos.append((self.path, self.headers["Content-Type"], corpo))
                self.send_response(estado)
                self.end_headers()

            def log_message(self, *_):
                pass

        servidor = http.server.HTTPServer(("127.0.0.1", 0), Pedido)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        return f"http://127.0.0.1:{servidor.server_port}/api/v2/alerts", recebidos

    def test_post_a_api_v2(self):
        url, recebidos = self.servidor(200)
        puxar.alertar(url, b"[]")
        self.assertEqual(recebidos, [("/api/v2/alerts", "application/json", b"[]")])

    def test_uma_recusa_levanta(self):
        url, _ = self.servidor(500)
        with self.assertRaises(OSError):
            puxar.alertar(url, b"[]")


class TestCli(unittest.TestCase):
    def test_a_referencia_e_so_o_repositorio(self):
        for ref in (f"{REFERENCIA}:staging", f"{REFERENCIA}@{D}"):
            with self.subTest(ref), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["puxar", "--referencia", ref, "--identidade", IDENTIDADE]), 2)

    def test_chega_ao_puxar(self):
        with mock.patch.object(puxar, "puxar", return_value=1) as chamado:
            self.assertEqual(cli.main(["puxar", "--referencia", "localhost:5000/kamba/release",
                                       "--identidade", IDENTIDADE]), 1)
        self.assertEqual(chamado.call_args.args[0].emissor, EMISSOR)


class TestManifesto(unittest.TestCase):
    """`infra/k3s/release/puxar.yaml`: o que o contrato do *job* pede, lido pelo leitor estrito."""

    @classmethod
    def setUpClass(cls) -> None:
        texto = (RAIZ / "infra/k3s/release/puxar.yaml").read_text(encoding="utf-8")
        cls.lista = yaml_estrito.ler(texto)
        cls.texto = texto
        cls.itens = cls.lista["items"]

    def do_tipo(self, tipo: str) -> list[dict]:
        return [o for o in self.itens if o["kind"] == tipo]

    def test_so_role_e_nunca_clusterrole_nem_secrets(self):
        self.assertEqual(self.do_tipo("ClusterRole") + self.do_tipo("ClusterRoleBinding"), [])
        espacos = {o["metadata"]["namespace"] for o in self.do_tipo("Role")}
        self.assertEqual(espacos, {"kamba-staging", "kube-system", "default"})
        for role in self.do_tipo("Role"):
            for regra in role["rules"]:
                self.assertNotIn("secrets", regra["resources"])
                self.assertNotIn("*", regra["verbs"] + regra["resources"] + regra["apiGroups"])
                if role["metadata"]["namespace"] != "kamba-staging":
                    self.assertEqual(regra["verbs"], ["get"])
                    self.assertEqual(len(regra["resourceNames"]), 1)
        for ligacao in self.do_tipo("RoleBinding"):
            self.assertEqual(ligacao["subjects"], [{"kind": "ServiceAccount", "name": "puxador",
                                                     "namespace": "kamba-release"}])
            self.assertEqual(ligacao["roleRef"]["kind"], "Role")
        # Nenhuma permissao no proprio espaco.
        self.assertNotIn("kamba-release", espacos)

    def test_as_leituras_de_fora_sao_as_do_aplicar(self):
        fora = {o["metadata"]["namespace"]: o["rules"][0] for o in self.do_tipo("Role")
                if o["metadata"]["namespace"] != "kamba-staging"}
        self.assertEqual(fora["kube-system"]["resourceNames"], ["kamba-ambiente"])
        self.assertEqual((fora["default"]["apiGroups"], fora["default"]["resourceNames"]),
                         (["discovery.k8s.io"], ["kubernetes"]))

    def test_o_cronjob(self):
        (cron,) = self.do_tipo("CronJob")
        self.assertEqual(cron["spec"]["concurrencyPolicy"], "Forbid")
        pod = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertIs(pod["automountServiceAccountToken"], True)
        self.assertEqual(pod["serviceAccountName"], "puxador")
        (contentor,) = pod["containers"]
        self.assertEqual(contentor["securityContext"], puxar.gerar.endurecimento(65534, 65534))
        self.assertEqual(pod["securityContext"], puxar.gerar.do_pod(65534))
        self.assertEqual(contentor["command"][:4], ["python", "-m", "release", "puxar"])
        # A imagem poe-na o operador: o gate 11 nao aceita um marcador.
        self.assertNotIn("image", contentor)
        # O token da conta monta-se so no Pod do CronJob.
        (conta,) = self.do_tipo("ServiceAccount")
        self.assertIs(conta["automountServiceAccountToken"], False)

    def test_os_argumentos_do_cronjob_sao_os_do_cli(self):
        (cron,) = self.do_tipo("CronJob")
        comando = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["command"]
        with mock.patch.object(puxar, "puxar", return_value=1) as chamado:
            self.assertEqual(cli.main(comando[3:]), 1)
        opcoes = chamado.call_args.args[0]
        self.assertTrue(opcoes.identidade.endswith("/.github/workflows/release.yaml@refs/heads/main"))

    def test_o_passo_do_operador_poe_a_imagem(self):
        """O comando do cabecalho, sem o `kubectl`: a imagem chega ao CronJob, e so a ele."""
        linha = next(x for x in self.texto.splitlines() if "yaml_estrito as y" in x)
        programa = linha.split("python -c '", 1)[1].rsplit("'", 1)[0]
        imagem = f"{REFERENCIA}@{D}"
        saida = io.StringIO()
        with mock.patch("sys.argv", ["-c", str(RAIZ / "infra/k3s/release/puxar.yaml"), imagem]), \
                contextlib.redirect_stdout(saida):
            exec(programa, {})  # noqa: S102 — o comando do cabecalho, tal e qual
        itens = json.loads(saida.getvalue())["items"]
        (cron,) = [o for o in itens if o["kind"] == "CronJob"]
        self.assertEqual(cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"], imagem)
        self.assertEqual(len(itens), len(self.itens))

    def test_o_alertmanager_recebe_so_do_espaco_do_job_e_na_porta_dele(self):
        (politica,) = [o for o in self.do_tipo("NetworkPolicy") if o["metadata"]["namespace"] == "kamba-staging"]
        self.assertEqual(politica["spec"]["podSelector"], {"matchLabels": {"app.kubernetes.io/name": "alertmanager"}})
        self.assertEqual(politica["spec"]["policyTypes"], ["Ingress"])
        self.assertEqual(politica["spec"]["ingress"], [{
            "from": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kamba-release"}}}],
            "ports": [{"port": 9093, "protocol": "TCP"}],
        }])
        # A porta e a que o Alertmanager escuta, e a do URL do alerta.
        alertmanager = (RAIZ / "infra/k3s/staging/manifestos/alertmanager.yaml").read_text(encoding="utf-8")
        self.assertIn('"--web.listen-address=0.0.0.0:9093"', alertmanager)
        self.assertIn(":9093/", puxar.ALERTMANAGER)

    def test_o_espaco_do_job_nega_por_omissao_e_so_sai_ao_que_usa(self):
        """Achado 5 da revisao: nada entra, e so sai o DNS, a 443, a 6443 e o Alertmanager."""
        (politica,) = [o for o in self.do_tipo("NetworkPolicy") if o["metadata"]["namespace"] == "kamba-release"]
        spec = politica["spec"]
        self.assertEqual((spec["podSelector"], spec["policyTypes"]), ({}, ["Ingress", "Egress"]))
        self.assertNotIn("ingress", spec)
        saidas = {
            json.dumps(regra["to"], sort_keys=True): sorted((p["protocol"], p["port"]) for p in regra["ports"])
            for regra in spec["egress"]
        }
        def no(espaco):
            return {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": espaco}}}
        self.assertEqual(saidas, {
            json.dumps([no("kube-system")], sort_keys=True): [("TCP", 53), ("UDP", 53)],
            json.dumps([{"ipBlock": {"cidr": "0.0.0.0/0"}}], sort_keys=True): [("TCP", 443), ("TCP", 6443)],
            json.dumps([no("kamba-staging") | {"podSelector": {"matchLabels": {"app.kubernetes.io/name": "alertmanager"}}}],
                       sort_keys=True): [("TCP", 9093)],
        })


class TestReserva(Ensaio):
    """KAM-468: com `staging` reservado, a instalação espera; e reserva-o enquanto corre."""

    def medir(self, momento=AGORA) -> str:
        return reserva.reservar_medicao(self.mundo.reservas.kubectl, "ramo-a", "carrinho", agora=momento)["id"]

    def test_reservado_nao_escreve_nada_diz_de_quem_e_e_sai_0(self):
        self.medir()
        feitas = len(self.mundo.reservas.pedidos)
        codigo, dito = self.puxar()
        self.assertEqual(codigo, 0)
        self.assertIn("reservado: medicao de ramo-a (carrinho), ate 2026-12-10T12:45:00Z", dito)
        self.assertEqual(self.mundo.escritas(), [])
        self.assertEqual(self.mundo.reservas.pedidos[feitas:], [("get", "configmap", reserva.NOME, "--ignore-not-found", "-o", "json")])
        self.assertEqual((self.mundo.extraidas, self.mundo.alertas, self.mundo.registo), ([], [], None))

    def test_depois_de_libertada_instala_a_que_a_etiqueta_diz_agora(self):
        dono = self.medir()
        self.assertEqual(self.puxar()[0], 0)
        self.mundo.atestacoes = [envelope(predicado(corrida=9), sha="e" * 64)]
        self.assertEqual(self.puxar()[0], 0)
        reserva.libertar(self.mundo.reservas.kubectl, dono, AGORA)
        self.puxar()
        self.assertEqual((self.mundo.registo["corrida"], self.mundo.registo["staging"]), ("9", "implantado"))
        self.assertEqual(len(self.mundo.extraidas), 1, "duas releases durante a reserva dão uma instalação")

    def test_quem_mediu_e_morreu_nao_trava_para_sempre(self):
        self.medir(AGORA - dt.timedelta(minutes=46))
        self.puxar()
        self.assertEqual(self.mundo.registo["staging"], "implantado")

    def test_a_medicao_que_chega_durante_as_assinaturas_ganha(self):
        self.mundo.reservas.antes_de_escrever = self.medir
        codigo, dito = self.puxar()
        self.assertEqual(codigo, 0)
        self.assertIn("ficou reservado entretanto", dito)
        self.assertEqual((self.mundo.gravados, self.mundo.no_staging), ([], None))

    def test_a_instalacao_reserva_enquanto_corre_e_liberta_no_fim(self):
        for estado in (("implantado", 0), ("revertido", 1)):
            with self.subTest(estado=estado):
                self.mundo.registo, self.mundo.staging = None, estado
                self.puxar()
                self.assertEqual(self.mundo.reserva_no_staging["tipo"], "instalacao")
                self.assertTrue(reserva.activa(self.mundo.reserva_no_staging, AGORA))
                self.assertFalse(reserva.activa(self.mundo.reservas.dados(reserva.NOME), AGORA))

    def test_o_em_curso_que_nao_se_grava_liberta_na_mesma(self):
        self.mundo.grava = 1
        self.assertEqual(self.puxar()[0], 2)
        self.assertFalse(reserva.activa(self.mundo.reservas.dados(reserva.NOME), AGORA))

    def test_a_corrida_morta_deixa_a_reserva_e_a_release_seguinte_toma_a(self):
        """O espaço pode estar misto, ou a outra corrida viva (um `Job` à mão): não se abre a quem mede."""
        reserva.tomar(self.mundo.reservas.kubectl, reserva.INSTALACAO, "puxar", "commit", AGORA)
        self.mundo.registo = {"digest": D, "corrida": "7", "commit": COMMIT, "staging": "em_curso"}
        for codigo in (1, 0):
            self.assertEqual(self.puxar()[0], codigo)
            self.assertEqual(self.mundo.registo["staging"], "interrompida")
            self.assertTrue(reserva.activa(self.mundo.reservas.dados(reserva.NOME), AGORA))
        self.mundo.atestacoes = [envelope(predicado(corrida=9), sha="e" * 64)]
        self.puxar()
        self.assertEqual(self.mundo.registo["staging"], "implantado")

    def test_a_reserva_que_sobrou_de_uma_instalacao_acabada_liberta_se(self):
        self.mundo.registo = {"digest": D, "corrida": "7", "commit": COMMIT, "staging": "implantado"}
        reserva.tomar(self.mundo.reservas.kubectl, reserva.INSTALACAO, "puxar", "commit", AGORA)
        self.assertEqual(self.puxar()[0], 0)
        self.medir()
        self.assertEqual(self.puxar()[0], 0)
        self.assertEqual(self.mundo.reservas.dados(reserva.NOME)["tipo"], "medicao", "a de quem mede não se toca")
        self.assertTrue(reserva.activa(self.mundo.reservas.dados(reserva.NOME), AGORA))

    def test_a_urgente_deixa_instalar_por_cima_de_quem_media(self):
        self.medir()
        reserva.tomar(self.mundo.reservas.kubectl, reserva.URGENTE, "ramo-b", "KAM-1", AGORA, commit="f" * 12)
        self.assertEqual(self.puxar()[0], 0)
        self.assertEqual(self.mundo.gravados, [], "espera pela correcção, e não gasta a urgente na release anterior")
        reserva.tomar(self.mundo.reservas.kubectl, reserva.URGENTE, "ramo-b", "KAM-1", AGORA, commit=COMMIT[:12])
        self.puxar()
        self.assertEqual(self.mundo.registo["staging"], "implantado")
        self.assertEqual(self.mundo.reservas.dados(reserva.NOME)["urgente_quem"], "ramo-b")

    def test_a_conta_do_puxar_ja_tem_as_permissoes_que_a_reserva_pede(self):
        documento = yaml_estrito.ler((RAIZ / "infra/k3s/release/puxar.yaml").read_text(encoding="utf-8"))
        papel = next(o for o in documento["items"] if o["kind"] == "Role" and o["metadata"]["namespace"] == reserva.ESPACO)
        verbos = next(r["verbs"] for r in papel["rules"] if r["resources"] == ["configmaps"])
        self.assertEqual(verbos, ["get", "create", "patch", "delete"])
        self.puxar()
        self.assertLessEqual({p[0] for p in self.mundo.reservas.pedidos}, set(verbos))


if __name__ == "__main__":
    unittest.main()
