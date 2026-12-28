"""O antivirus arranca a primeira, num volume vazio e sem rede (KAM-531, incidente de 2026-12-28).

A primeira instalacao em `staging` reverteu duas vezes. O manifesto corria o `/init` da imagem, que faz `chown` a pasta
das assinaturas: sem capacidades e recusado, e ele morre. E o volume vazio tapava as assinaturas que a imagem traz.

Nada disto se ve com o Docker como se usa todos os dias, porque ele enche um volume novo com o que a imagem la tem, e da-lhe
o dono dela. Aqui o volume e o do cluster: vazio, do `root`, e do grupo do Pod. O comando, a identidade, as montagens, os
limites e a sonda leem-se do manifesto, e nao se copiam para aqui.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import subprocess
import sys
import time
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import gerar, yaml_estrito  # noqa: E402

from .documentos import EICAR  # noqa: E402

#: A do manifesto, pelo espelho: confere-se o digest (KAM-067).
IMAGEM = (
    "ghcr.io/albinojimy/kamba/espelho/clamav/clamav:1.4"
    "@sha256:e52e6f2993b54546561fc1f574e5ceba98c05f1b09fc74471f54297cabb3f89b"
)
#: Segundos ate a sonda responder. A instalacao espera 120, e em `staging` 65 foram so a descarregar a imagem.
PRONTO_EM = 50


def docker(*args: str, entrada: bytes | None = None, exige: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *args], input=entrada, capture_output=True, timeout=300)
    if exige and r.returncode != 0:
        raise AssertionError(f"docker {args[0]}: {r.stderr.decode(errors='replace')[-600:]}")
    return r


class TestAntivirusAFrio(unittest.TestCase):
    def setUp(self) -> None:
        objectos = yaml_estrito.ler((RAIZ / gerar.MANIFESTOS / "antivirus.yaml").read_text(encoding="utf-8"))["items"]
        pod = next(o for o in objectos if o["kind"] == "Deployment")["spec"]["template"]["spec"]
        self.contentor = c = pod["containers"][0]
        self.assertEqual(c["image"].partition("@")[2], IMAGEM.partition("@")[2])
        seguranca, limites = c["securityContext"], c["resources"]["limits"]
        volumes = {v["name"]: v for v in pod["volumes"]}
        self.nome = f"kamba-antivirus-{secrets.token_hex(4)}"
        docker("volume", "create", self.nome)
        self.addCleanup(docker, "volume", "rm", "-f", self.nome, exige=False)
        self.addCleanup(docker, "rm", "-f", self.nome, exige=False)
        montagens: list[str] = []
        for m in c["volumeMounts"]:
            volume = volumes[m["name"]]
            if "persistentVolumeClaim" in volume:
                # `volume-nocopy`: o cluster nao enche o volume com o que a imagem tem naquela pasta.
                montagens += ["--mount", f"type=volume,src={self.nome},dst={m['mountPath']},volume-nocopy"]
            elif "configMap" in volume:
                montagens += ["-v", f"{RAIZ / 'infra/compose/antivirus'}:{m['mountPath']}:ro"]
            else:
                montagens += ["--tmpfs", f"{m['mountPath']}:size={volume['emptyDir']['sizeLimit'].removesuffix('i')},mode=1777"]
        docker("run", "--rm", "--user", "0:0", "--entrypoint", "sh", "--mount", f"type=volume,src={self.nome},dst=/v,volume-nocopy",
               IMAGEM, "-c", f"chown 0:{pod['securityContext']['fsGroup']} /v && chmod 2775 /v && [ -z \"$(ls -A /v)\" ]")
        self.assertEqual(seguranca["capabilities"], {"drop": ["ALL"]})
        comando = c.get("command", [])
        docker(
            "run", "-d", "--name", self.nome, "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--user", f"{seguranca['runAsUser']}:{seguranca['runAsGroup']}", "--group-add", str(pod["securityContext"]["fsGroup"]),
            "--memory", limites["memory"].removesuffix("i"), "--cpus", str(int(limites["cpu"].removesuffix("m")) / 1000),
            *montagens, *(["--entrypoint", comando[0]] if comando else []), IMAGEM, *comando[1:], *c.get("args", []),
        )
        self.inicio = time.monotonic()

    def _diagnostico(self) -> str:
        r = docker("logs", "--tail", "30", self.nome, exige=False)
        return (r.stdout + r.stderr).decode(errors="replace")

    def _examinar(self, conteudo: bytes) -> str:
        """O que o `clamd` diz de um ficheiro, com a configuracao dele."""
        r = docker("exec", "-i", self.nome, "clamdscan", "--config-file=/etc/kamba/antivirus/clamd.conf", "--no-summary",
                   "--stream", "-", entrada=conteudo, exige=False)
        return r.stdout.decode(errors="replace").strip()

    def test_volume_vazio_e_sem_rede(self) -> None:
        sonda = self.contentor["startupProbe"]["exec"]["command"]
        while docker("exec", self.nome, *sonda, exige=False).returncode != 0:
            estado = json.loads(docker("inspect", self.nome).stdout)[0]["State"]
            self.assertTrue(estado["Running"], f"morreu com {estado['ExitCode']}:\n{self._diagnostico()}")
            self.assertLess(time.monotonic() - self.inicio, PRONTO_EM, self._diagnostico())
            time.sleep(self.contentor["startupProbe"]["periodSeconds"])
        with contextlib.suppress(ValueError):  # um fluxo ja fechado
            print(f"antivirus a frio: pronto em {time.monotonic() - self.inicio:.0f} s")
        # Pronto quer dizer que procura: um que respondesse sem assinaturas dizia «limpo» a tudo.
        self.assertRegex(self._examinar(EICAR), "FOUND$")
        self.assertRegex(self._examinar(b"um papel qualquer"), "OK$")


if __name__ == "__main__":
    unittest.main()
