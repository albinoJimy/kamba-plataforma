"""O `infra/release/publicar.sh` repete o envio recusado, no máximo três vezes (KAM-621).

Corre o *script* verdadeiro com um `docker` falso no `PATH`, que falha os envios ou as
construções que o ensaio pedir, e com esperas de zero segundos.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
WORKFLOW = RAIZ / ".github/workflows/release.yaml"
GUIAO = RAIZ / "infra/release/publicar.sh"

DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$PASTA/chamadas"
case " $* " in
  *" --push "*)
    n=$(grep -c -- ' --push ' "$PASTA/chamadas")
    [ "$n" -gt "$ENVIOS_QUE_FALHAM" ] || { echo 'blob unknown to registry' >&2; exit 7; }
    ;;
  *) [ "$CONSTROI" = sim ] || exit 5 ;;
esac
while [ $# -gt 0 ]; do
  [ "$1" != --metadata-file ] || echo '{"containerimage.digest": "sha256:novo"}' > "$2"
  shift
done
"""


class TestPublicar(unittest.TestCase):
    def correr(self, etiqueta: str, falham: int = 0, constroi: bool = True):
        with tempfile.TemporaryDirectory() as nome:
            pasta = Path(nome)
            falso = pasta / "docker"
            falso.write_text(DOCKER, encoding="utf-8")
            falso.chmod(0o755)
            metadata = pasta / "metadata.json"
            metadata.write_text("velho", encoding="utf-8")
            feito = subprocess.run(
                ["bash", str(GUIAO), str(metadata), etiqueta, "-f", "x/Dockerfile", "."],
                env={
                    **os.environ,
                    "PATH": f"{pasta}:{os.environ['PATH']}",
                    "PASTA": nome,
                    "ENVIOS_QUE_FALHAM": str(falham),
                    "CONSTROI": "sim" if constroi else "nao",
                    "KAMBA_ESPERAS_DO_ENVIO": "0 0",
                },
                capture_output=True,
                text=True,
                timeout=30,
            )
            chamadas = (pasta / "chamadas").read_text(encoding="utf-8").splitlines()
            escrito = metadata.read_text(encoding="utf-8") if metadata.exists() else None
        return feito, chamadas, escrito

    @staticmethod
    def envios(chamadas: list[str]) -> int:
        return sum(" --push " in linha for linha in chamadas)

    def fixos(self, chamadas: list[str]) -> None:
        for linha in chamadas:
            self.assertIn("--platform linux/amd64 --provenance=false --sbom=false", linha)
            self.assertTrue(linha.endswith("-f x/Dockerfile ."), linha)

    def test_o_envio_que_passa_a_primeira_faz_uma_so_chamada(self) -> None:
        feito, chamadas, escrito = self.correr("r/x:abc")
        self.assertEqual((feito.returncode, len(chamadas)), (0, 1))
        self.assertIn("--tag r/x:abc --push", chamadas[0])
        self.fixos(chamadas)
        self.assertIn("sha256:novo", escrito)

    def test_duas_recusas_do_registo_e_a_terceira_passa(self) -> None:
        feito, chamadas, escrito = self.correr("r/x:abc", falham=2)
        self.assertEqual((feito.returncode, self.envios(chamadas)), (0, 3))
        self.fixos(chamadas)
        self.assertIn("sha256:novo", escrito)

    def test_tres_recusas_param_a_release_e_nao_deixam_um_digest_velho(self) -> None:
        feito, chamadas, escrito = self.correr("r/x:abc", falham=99)
        self.assertEqual((feito.returncode, self.envios(chamadas)), (7, 3))
        self.assertIsNone(escrito)

    def test_a_imagem_que_nao_constroi_nao_se_repete(self) -> None:
        feito, chamadas, _ = self.correr("r/x:abc", falham=99, constroi=False)
        self.assertEqual((feito.returncode, self.envios(chamadas)), (7, 1))

    def test_num_pr_so_constroi(self) -> None:
        feito, chamadas, _ = self.correr("")
        self.assertEqual((feito.returncode, len(chamadas), self.envios(chamadas)), (0, 1, 0))
        self.assertNotIn("--tag", chamadas[0])
        self.fixos(chamadas)

    def test_sao_duas_esperas_por_omissao(self) -> None:
        # O ensaio troca as esperas por zeros: o numero verdadeiro le-se do guiao.
        self.assertIn('"${KAMBA_ESPERAS_DO_ENVIO-20 60}"', GUIAO.read_text(encoding="utf-8"))

    def test_o_workflow_so_publica_por_aqui(self) -> None:
        texto = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(texto.count("bash infra/release/publicar.sh "), 2)
        self.assertNotIn("--push", texto)
        so_fora_de_pr = '[ "$GITHUB_EVENT_NAME" = pull_request ] || etiqueta="$REPO:$GITHUB_SHA"'
        self.assertEqual(texto.count(so_fora_de_pr), 2)
        self.assertEqual(texto.count("--build-arg KAMBA_COMMIT_SHA=${{ github.sha }}"), 1)
        self.assertEqual(texto.count('if [ "$digest" != "$servido" ]; then'), 2)
        # Conferir o digest e assinar continuam nos dois jobs que publicam.
        self.assertEqual(texto.count('servido=$(crane digest "$REPO:$GITHUB_SHA")'), 2)
        self.assertEqual(texto.count('cosign sign --yes "$IMAGEM"'), 2)


if __name__ == "__main__":
    unittest.main()
