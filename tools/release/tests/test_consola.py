"""O aviso da consola do servidor desactualizada (KAM-613)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import types
import unittest
from pathlib import Path

from k3s_staging.ambiente import PROD, STAGING

from release import consola

RAIZ = Path(__file__).resolve().parents[3]


class TestConsola(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        programa = self.raiz / consola.PROGRAMA
        programa.parent.mkdir(parents=True)
        programa.write_bytes(b"o programa")
        self.certa = hashlib.sha256(b"o programa").hexdigest()

    def dizer(self, lido: str | Exception, amb=PROD) -> str:
        def exigir(*args: str, tempo: float) -> str:
            self.assertEqual(args[:3], ("get", "configmap", "kamba-consola"))
            if isinstance(lido, Exception):
                raise lido
            return lido

        return consola.dizer(lambda: self.raiz, types.SimpleNamespace(exigir=exigir, amb=amb))

    def test_a_desta_release(self) -> None:
        self.assertEqual(self.dizer(json.dumps({"data": {"sha256": self.certa}})), "consola do servidor: a desta release")

    def test_atrasada_ou_por_por(self) -> None:
        for lido in ("", json.dumps({"data": {"sha256": "0" * 64}}), json.dumps({"metadata": {}})):
            with self.subTest(lido):
                self.assertRegex(self.dizer(lido), r"^AVISO: .*consola-de-producao\.sh")
        self.assertIn("acesso-de-excepcao.sh", self.dizer("", STAGING))

    def test_nunca_levanta(self) -> None:
        for lido in (RuntimeError("rede"), "{", "[]"):
            with self.subTest(lido):
                self.assertTrue(self.dizer(lido).startswith("aviso: nao se sabe"))
        def sem_arvore() -> Path:
            raise OSError("crane export saiu com 1")

        self.assertTrue(consola.dizer(sem_arvore, types.SimpleNamespace(amb=PROD)).startswith("aviso: nao se sabe"))
        (self.raiz / consola.PROGRAMA).unlink()
        self.assertTrue(self.dizer("").startswith("aviso: nao se sabe"))

    def test_os_guioes_existem_e_a_soma_e_a_do_ficheiro_que_eles_poem(self) -> None:
        pasta = RAIZ / "infra/k3s/instalacao"
        for guiao in consola.GUIAO.values():
            self.assertIn('. "$AQUI/portao.sh"', (pasta / guiao).read_text(encoding="utf-8"))
        portao = (pasta / "portao.sh").read_text(encoding="utf-8")
        self.assertIn('FONTE="$AQUI/../../modules/host-base/kamba_breakglass.py"', portao)
        self.assertIn(f'"name": "{consola.MAPA}"', portao)


if __name__ == "__main__":
    unittest.main()
