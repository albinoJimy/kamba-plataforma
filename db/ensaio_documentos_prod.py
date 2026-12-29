"""Os documentos de uma loja nova pelo antivirus e pelo conversor de **producao** (KAM-591).

    python db/ensaio_documentos_prod.py --imagem-do-agr <imagem>

O gate 5 corre a mesma volta com um antivirus que so fala o protocolo e com o conversor sem limites. Aqui os dois sao
contentores, com a imagem, a identidade, o comando, as montagens, a memoria e o CPU dos manifestos de `prod`. O dono, a pagina,
o `onboarding-lote`, a base e a fila sao os do gate 5, e o lote corre como processo: diz-se o pico de memoria dele.

**Nao corre em gate nenhum**: pede a imagem do AGR construida e 1 GiB de assinaturas. O que nao prova: o cluster, a regra de
rede (o Docker publica as portas dos dois) e a descarga das assinaturas novas, que aqui nao tem saida.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ / "db"), str(RAIZ / "tools")]

import gate_bd  # noqa: E402
from k3s_staging import yaml_estrito  # noqa: E402
from PIL import Image  # noqa: E402

MANIFESTOS = RAIZ / "infra/k3s/prod/manifestos"
MARCA = f"kamba-ensaio-591-{secrets.token_hex(3)}"
#: O que se corre da bateria do gate 5, com os dois verdadeiros.
DO_GATE_5 = (
    "test_uma_loja_certa_aprova_se_sozinha", "test_o_que_nao_se_le_repete_se",
    "test_o_que_ataca_nao_entra_e_nao_para_os_outros", "test_dois_donos_ao_mesmo_tempo_e_ninguem_ve_o_do_outro",
)


def docker(*args: str, exige: bool = True) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=300)
    if exige and r.returncode != 0:
        raise AssertionError(f"docker {args[0]}: {r.stderr[-600:]}")
    return r.stdout.strip()


class Contentor:
    """Um Pod de `prod`, com a porta dele publicada em `127.0.0.1`."""

    def __init__(self, servico: str, porta: int, imagem: str | None = None) -> None:
        objectos = yaml_estrito.ler((MANIFESTOS / f"{servico}.yaml").read_text(encoding="utf-8"))["items"]
        pod = next(o for o in objectos if o["kind"] == "Deployment")["spec"]["template"]["spec"]
        c = pod["containers"][0]
        self.nome, self.servico, self.limites = f"{MARCA}-{servico}", servico, c["resources"]["limits"]
        self.sonda = c["startupProbe"]
        volumes, montagens = {v["name"]: v for v in pod["volumes"]}, []
        for m in c["volumeMounts"]:
            v = volumes[m["name"]]
            if "persistentVolumeClaim" in v:
                docker("volume", "create", self.nome)
                montagens += ["--mount", f"type=volume,src={self.nome},dst={m['mountPath']}"]
            elif "configMap" in v:
                montagens += ["-v", f"{RAIZ / 'infra/compose' / servico}:{m['mountPath']}:ro"]
            else:
                montagens += ["--tmpfs", f"{m['mountPath']}:size={v['emptyDir']['sizeLimit'].removesuffix('i')},mode=1777"]
        s, comando = c["securityContext"], c.get("command", [])
        assert s["capabilities"] == {"drop": ["ALL"]} and s["readOnlyRootFilesystem"] is True, s
        memoria = self.limites["memory"].removesuffix("i")
        # Uma porta nossa, e nao uma do Docker: essa mudava quando o antivirus volta.
        with socket.create_server(("127.0.0.1", 0)) as livre:
            self.porta = livre.getsockname()[1]
        docker("run", "-d", "--name", self.nome, "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
               "--user", f"{s['runAsUser']}:{s['runAsGroup']}", "--memory", memoria, "--memory-swap", memoria,
               "--cpus", str(int(self.limites["cpu"].removesuffix("m")) / 1000), "-p", f"127.0.0.1:{self.porta}:{porta}",
               *(x for e in c.get("env", []) for x in ("-e", f"{e['name']}={e['value']}")), *montagens,
               *(["--entrypoint", comando[0]] if comando else []), imagem or c["image"].replace("ghcr.io/albinojimy/kamba/espelho/", ""),
               *comando[1:], *c.get("args", []))
        self.server_address = ("127.0.0.1", self.porta)
        self.esperar()

    def responde(self) -> bool:
        if "exec" in self.sonda:
            return subprocess.run(["docker", "exec", self.nome, *self.sonda["exec"]["command"]], capture_output=True).returncode == 0
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.porta}{self.sonda['httpGet']['path']}", timeout=4) as r:
                return r.status == 200
        except OSError:
            return False

    def esperar(self) -> None:
        inicio = time.monotonic()
        while not self.responde():
            if time.monotonic() - inicio > 120:
                raise AssertionError(f"{self.servico}: nao ficou pronto\n{docker('logs', '--tail', '20', self.nome, exige=False)}")
            time.sleep(1)
        print(f"  {self.servico}: pronto em {time.monotonic() - inicio:.0f} s", flush=True)

    def pico(self) -> str:
        v2 = "cat /sys/fs/cgroup/memory.peak /sys/fs/cgroup/memory.events"
        v1 = "cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes /sys/fs/cgroup/memory/memory.oom_control"
        lido = docker("exec", self.nome, "sh", "-c", f"{v2} 2>/dev/null || {v1}").splitlines()
        assert "oom_kill 0" in lido, f"{self.servico}: {lido}"
        return f"{self.servico}: pico {int(lido[0]) >> 20} MiB de {self.limites['memory']}, sem mortes por memoria"

    # O que a bateria do gate 5 faz ao antivirus de brincar, feito ao verdadeiro.
    @property
    def ligado(self) -> bool:
        return True

    @ligado.setter
    def ligado(self, valor: bool) -> None:
        parado = docker("inspect", "-f", "{{.State.Paused}}", self.nome) == "true"
        if valor == parado:
            docker("unpause" if valor else "pause", self.nome)

    def parar(self) -> int:
        self.ligado = True
        print("  antes de parar,", self.pico())  # os contadores recomecam com o contentor
        docker("stop", "-t", "5", self.nome)
        return self.porta

    def voltar(self) -> Contentor:
        docker("start", self.nome)
        self.esperar()
        return self


def correr(ambiente: dict[str, str], _suite: str, imagem: str) -> int:
    os.environ.update(ambiente)
    from tests_integracao import documentos, test_documentos_da_loja as gate5

    antivirus, conversor = Contentor("antivirus", 3310), Contentor("conversor", 3018, imagem)

    class DocumentosDeProd(gate5.TestDocumentosDaLoja):
        def test_quatro_donos_com_ficheiros_de_8_mib(self) -> None:
            """O pior caso do KAM-531: quatro registos ao mesmo tempo, cada um com um ficheiro a rocar o limite."""
            donos = [self.registar() for _ in range(4)]
            cheio = lambda papel: (p := papel("bi")) + b"\0" * (8 * 1024 * 1024 - 1024 - len(p))  # noqa: E731
            with ThreadPoolExecutor(4) as em_paralelo:
                respostas = list(em_paralelo.map(lambda d: self.enviar(d[1], "bi", cheio(d[2])), donos))
            print("  quatro ficheiros de 8 MiB ao mesmo tempo:", [(r["aceite"], r.get("legivel") or r.get("motivo")) for r in respostas])
            for (_, dono, papel), r in zip(donos, respostas, strict=True):
                if not r["aceite"]:  # ocupado diz-se, e o dono repete
                    self.assertEqual(r["motivo"], "mais_tarde")
                    r = self.enviar(dono, "bi", cheio(papel))
                self.assertTrue(r["aceite"] and r["legivel"], r)

        def enviar(self, dono: str, tipo: str, ficheiro: bytes) -> dict:
            # O antivirus de brincar acha o EICAR em qualquer sitio. O verdadeiro so o acha no principio de um ficheiro ou de
            # um objecto dentro dele: colado ao fim de uma fotografia passa (medido aqui). Vai num PDF, como em `staging`.
            if documentos.EICAR in ficheiro:
                objecto = b"7 0 obj<</Length %d>>stream\n%s\nendstream endobj\ntrailer" % (len(documentos.EICAR), documentos.EICAR)
                ficheiro = documentos.digital(["NOME: RITA"], secrets.randbelow(10 ** 6)).replace(b"trailer", objecto)
            return super().enviar(dono, tipo, ficheiro)

        def test_o_conversor_le_as_letras_ao_lado_de_uma_fotografia_grande(self) -> None:
            """Sem o `Leitor` do gate 5 pelo meio: as paginas e as letras sao do contentor."""
            def pedir(caminho: str, corpo: bytes) -> tuple[int, bytes]:
                pedido = urllib.request.Request(f"http://127.0.0.1:{conversor.porta}{caminho}", data=corpo, method="POST")
                try:
                    with urllib.request.urlopen(pedido, timeout=90) as r:
                        return r.status, r.read()
                except urllib.error.HTTPError as erro:
                    return erro.code, erro.read()

            grande = io.BytesIO()
            Image.effect_noise((7300, 5450), 60).save(grande, "JPEG", quality=10)
            pdf = documentos.papel(["NOME: RITA ENSAIO", "NIF: 5000123456"], 591, "PDF", paginas=3)
            with ThreadPoolExecutor(4) as em_paralelo:
                fotografia = em_paralelo.submit(pedir, "/paginas?formato=jpeg&maximo=3", grande.getvalue())
                codigo, lido = pedir("/paginas?formato=pdf&maximo=3", pdf)
                self.assertEqual(codigo, 200)
                fim = 4 + int.from_bytes(lido[:4], "big")
                primeira, folha = json.loads(lido[4:fim])["paginas"][0], io.BytesIO()
                tamanho = primeira["largura"], primeira["altura"]
                Image.frombytes("L", tamanho, lido[fim:fim + tamanho[0] * tamanho[1]]).save(folha, "PNG")
                png = folha.getvalue()
                letras = [em_paralelo.submit(pedir, "/tsv", png) for _ in range(3)]
                self.assertEqual(fotografia.result()[0], 200)
                print(f"  fotografia de 39,8 MP, {len(grande.getvalue()) >> 10} KiB: {fotografia.result()[0]}")
                for l in letras:
                    codigo, tsv = l.result()
                    self.assertEqual(codigo, 200)
                    self.assertIn(b"5000123456", tsv)
            self.assertEqual(conversor.responde(), True)

        @classmethod
        def tearDownClass(cls) -> None:
            estado = Path(f"/proc/{cls.lote.popen.pid}/status").read_text()
            alto = next(l for l in estado.splitlines() if l.startswith("VmHWM"))
            print(f"  onboarding-lote: pico {int(alto.split()[1]) >> 10} MiB (o processo inteiro, codigo incluido); em prod tem 512")
            super().tearDownClass()

    class ComoProcesso:
        """O conversor, com o que a bateria pede a um processo que ela lancou."""
        registo = Path(f"/tmp/{MARCA}-conversor.log")
        def vivo(self) -> bool: return docker("inspect", "-f", "{{.State.Running}}", conversor.nome) == "true"  # noqa: E704
        def parar(self) -> None: self.registo.write_text(docker("logs", conversor.nome))  # noqa: E704
        def diagnostico(self) -> str: return docker("logs", "--tail", "20", conversor.nome)  # noqa: E704

    ComoProcesso().parar()
    lancado = gate5.lancar_python
    leitor = documentos.Leitor
    documentos.Antivirus = lambda porta=0: antivirus.voltar() if porta else antivirus
    documentos.Leitor = lambda _porta: leitor(conversor.porta)
    gate5.lancar_python = lambda *_a: ComoProcesso()
    esperar = DocumentosDeProd.esperar_que_responda
    DocumentosDeProd.esperar_que_responda = classmethod(
        lambda cls, processo, porta: None if isinstance(processo, ComoProcesso) else esperar(processo, porta))
    try:
        nomes = (*DO_GATE_5, "test_quatro_donos_com_ficheiros_de_8_mib",
                 "test_o_conversor_le_as_letras_ao_lado_de_uma_fotografia_grande")
        r = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(DocumentosDeProd(n) for n in nomes))
        print(" ", antivirus.pico())
        print(" ", conversor.pico())
        return 0 if r.wasSuccessful() and r.testsRun >= len(nomes) and not r.skipped else 1
    finally:
        gate5.lancar_python = lancado


def principal() -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--imagem-do-agr", required=True, help="a imagem construida do services/agr/Dockerfile")
    imagem = a.parse_args().imagem_do_agr
    try:
        return gate_bd.com_contentor("tests_integracao", correr=lambda amb, s: correr(amb, s, imagem))
    finally:
        for n in ("antivirus", "conversor"):
            docker("rm", "-f", f"{MARCA}-{n}", exige=False)
            docker("volume", "rm", "-f", f"{MARCA}-{n}", exige=False)
        Path(f"/tmp/{MARCA}-conversor.log").unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(principal())
