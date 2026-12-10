"""KAM-328, critério 7: cada revisão nova declara a fase, e `expand`/`contract` têm `down`."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from release import migracoes
from release.tests.apoio import RAIZ

#: A primeira revisão que a regra apanha: a seguir à última dispensada.
NOVA = f"{migracoes.DISPENSADAS_ATE + 1:04d}"

COM_DOWN = 'def upgrade():\n    op.execute("x")\n\n\ndef downgrade():\n    op.execute("y")\n'
SEM_DOWN = 'def upgrade():\n    op.execute("x")\n'
DOWN_VAZIO = SEM_DOWN + '\n\ndef downgrade():\n    """Nada."""\n    pass\n'


class TestVerificar(unittest.TestCase):
    def setUp(self) -> None:
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.raiz = Path(temporario.name)
        self.pasta = self.raiz / "db" / "migrations" / "versions"
        self.pasta.mkdir(parents=True)

    def _revisao(self, nome: str, texto: str) -> None:
        (self.pasta / nome).write_text(texto, encoding="utf-8")

    def _um_achado(self, contem: str) -> None:
        achados = migracoes.verificar(self.raiz)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(contem, achados[0])

    def test_conformes_nao_dao_achado(self) -> None:
        self._revisao(f"{NOVA}_a.py", 'fase = "expand"\n' + COM_DOWN)
        self._revisao("0102_b.py", 'fase: str = "contract"\n' + COM_DOWN)
        self._revisao("0103_c.py", 'fase = "expand-only"\n' + SEM_DOWN)
        self._revisao("0104_d.py", 'fase = "expand-only"\n' + DOWN_VAZIO)
        self.assertEqual(migracoes.verificar(self.raiz), [])

    def test_sem_fase(self) -> None:
        self._revisao(f"{NOVA}_a.py", COM_DOWN)
        self._um_achado(f"{NOVA}_a.py: falta `fase")

    def test_fase_invalida(self) -> None:
        for valor in ("'expandir'", "'Expand'", "None", "FASE"):
            with self.subTest(valor=valor):
                self._revisao(f"{NOVA}_a.py", f"fase = {valor}\n" + COM_DOWN)
                self._um_achado(f"e é {valor}")

    def test_fase_so_dentro_de_uma_funcao_nao_conta(self) -> None:
        self._revisao(f"{NOVA}_a.py", 'def _f():\n    fase = "expand"\n' + COM_DOWN)
        self._um_achado("falta `fase")

    def test_expand_e_contract_com_down_vazio(self) -> None:
        corpos = {
            "pass": DOWN_VAZIO,
            "...": SEM_DOWN + "\n\ndef downgrade():\n    ...\n",
            "raise": SEM_DOWN + '\n\ndef downgrade():\n    raise NotImplementedError("não")\n',
            "sem downgrade": SEM_DOWN,
        }
        for fase in ("expand", "contract"):
            for caso, corpo in corpos.items():
                with self.subTest(fase=fase, caso=caso):
                    self._revisao(f"{NOVA}_a.py", f'fase = "{fase}"\n' + corpo)
                    self._um_achado(f"a fase {fase} exige um downgrade()")

    def test_revisao_dispensada(self) -> None:
        self._revisao(f"{migracoes.DISPENSADAS_ATE:04d}_antiga.py", SEM_DOWN)
        self._revisao("0001_primeira.py", 'fase = "expandir"\n' + DOWN_VAZIO)
        self.assertEqual(migracoes.verificar(self.raiz), [])
        self._revisao(f"{migracoes.DISPENSADAS_ATE + 1:04d}_nova.py", SEM_DOWN)
        self._um_achado("_nova.py: falta `fase")

    def test_ilegivel_e_achado_mesmo_dispensada(self) -> None:
        for nome in ("0001_antiga.py", f"{NOVA}_nova.py"):
            with self.subTest(nome=nome):
                for antigo in self.pasta.iterdir():
                    antigo.unlink()
                self._revisao(nome, 'fase = "expand"\ndef downgrade(:\n')
                self._um_achado(f"{nome}: o ast não o lê")

    def test_bytes_nulos_sao_ilegiveis(self) -> None:
        (self.pasta / f"{NOVA}_a.py").write_bytes(b'fase = "expand"\x00\n')
        self._um_achado("o ast não o lê")

    def test_nome_fora_do_padrao(self) -> None:
        self._revisao("101_curta.py", 'fase = "expand"\n' + COM_DOWN)
        self._um_achado("o nome não segue")

    def test_directorio_em_falta(self) -> None:
        achados = migracoes.verificar(self.raiz / "outra")
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("não existe", achados[0])


class TestArvoreReal(unittest.TestCase):
    def test_a_arvore_do_repositorio_esta_conforme(self) -> None:
        # Sem revisões, os zero achados não provavam nada.
        self.assertTrue(any((RAIZ / "db" / "migrations" / "versions").glob("0001_*.py")))
        self.assertEqual(migracoes.verificar(RAIZ), [])


if __name__ == "__main__":
    unittest.main()
