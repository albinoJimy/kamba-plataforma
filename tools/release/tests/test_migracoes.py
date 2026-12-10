"""KAM-328, critério 7: cada revisão nova declara a fase, e `expand`/`contract` têm `down`.

KAM-336: «nova» é a que a árvore acrescenta face a uma base, e não a que passa de um número.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from release import migracoes
from release.tests.apoio import RAIZ

NOVA = "0102"

COM_DOWN = 'def upgrade():\n    op.execute("x")\n\n\ndef downgrade():\n    op.execute("y")\n'
SEM_DOWN = 'def upgrade():\n    op.execute("x")\n'
DOWN_VAZIO = SEM_DOWN + '\n\ndef downgrade():\n    """Nada."""\n    pass\n'


class _ComRepositorio(unittest.TestCase):
    """Um repositório git temporário: a base é o primeiro commit, vazio de revisões."""

    def setUp(self) -> None:
        temporario = tempfile.TemporaryDirectory()
        self.addCleanup(temporario.cleanup)
        self.raiz = Path(temporario.name)
        self.pasta = self.raiz / "db" / "migrations" / "versions"
        self.pasta.mkdir(parents=True)
        self._git("init", "-q")
        (self.raiz / "LEIA").write_text("base\n", encoding="utf-8")
        self.base = self._commit()

    def _git(self, *argumentos: str) -> str:
        ambiente = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@exemplo.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@exemplo.invalid")
        return subprocess.run(
            ["git", "-C", str(self.raiz), "-c", "commit.gpgsign=false", "-c", "core.hooksPath=",
             *argumentos],
            capture_output=True, text=True, check=True, env=ambiente,
        ).stdout.strip()

    def _commit(self) -> str:
        self._git("add", "-A")
        self._git("commit", "-q", "--allow-empty", "-m", "x")
        return self._git("rev-parse", "HEAD")

    def _revisao(self, nome: str, texto: str) -> None:
        # O git não guarda pastas vazias: um checkout pode tê-la levado.
        self.pasta.mkdir(parents=True, exist_ok=True)
        (self.pasta / nome).write_text(texto, encoding="utf-8")


class TestVerificar(_ComRepositorio):
    """As regras da fase, sobre revisões que a árvore acrescenta face à base."""

    def _revisao(self, nome: str, texto: str) -> None:
        super()._revisao(nome, texto)
        self._commit()

    def _um_achado(self, contem: str) -> None:
        achados = migracoes.verificar(self.raiz, self.base)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(contem, achados[0])

    def test_conformes_nao_dao_achado(self) -> None:
        self._revisao(f"{NOVA}_a.py", 'fase = "expand"\n' + COM_DOWN)
        self._revisao("0102_b.py", 'fase: str = "contract"\n' + COM_DOWN)
        self._revisao("0103_c.py", 'fase = "expand-only"\n' + COM_DOWN)
        self.assertEqual(migracoes.verificar(self.raiz, self.base), [])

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

    def test_todas_as_fases_com_down_vazio(self) -> None:
        # KAM-336, decisão do fundador de 2026-12-10: a `expand-only` também, porque
        # o gate 8 desce até `base` e parte sem um `downgrade()` que desfaça.
        corpos = {
            "pass": DOWN_VAZIO,
            "...": SEM_DOWN + "\n\ndef downgrade():\n    ...\n",
            "raise": SEM_DOWN + '\n\ndef downgrade():\n    raise NotImplementedError("não")\n',
            "sem downgrade": SEM_DOWN,
        }
        self.assertEqual(migracoes.FASES, ("expand", "contract", "expand-only"))
        for fase in migracoes.FASES:
            for caso, corpo in corpos.items():
                with self.subTest(fase=fase, caso=caso):
                    self._revisao(f"{NOVA}_a.py", f'fase = "{fase}"\n' + corpo)
                    self._um_achado(f"a fase {fase} exige um downgrade()")

    def test_ilegivel_e_achado_mesmo_fora_do_diff(self) -> None:
        for nome in ("0001_antiga.py", f"{NOVA}_nova.py"):
            with self.subTest(nome=nome):
                for antigo in self.pasta.iterdir():
                    antigo.unlink()
                self._revisao(nome, 'fase = "expand"\ndef downgrade(:\n')
                if nome.startswith("0001"):
                    self.base = self._git("rev-parse", "HEAD")
                self._um_achado(f"{nome}: o ast não o lê")

    def test_bytes_nulos_sao_ilegiveis(self) -> None:
        (self.pasta / f"{NOVA}_a.py").write_bytes(b'fase = "expand"\x00\n')
        self._commit()
        self._um_achado("o ast não o lê")

    def test_nome_fora_do_padrao(self) -> None:
        self._revisao("101_curta.py", 'fase = "expand"\n' + COM_DOWN)
        self._um_achado("o nome não segue")

    def test_directorio_em_falta(self) -> None:
        achados = migracoes.verificar(self.raiz / "outra", self.base)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("não existe", achados[0])


class TestBase(_ComRepositorio):
    """KAM-336: o que conta como novo lê-se do git, e uma base que não se lê é erro."""

    def test_nova_sem_fase_falha_e_antiga_fora_do_diff_passa(self) -> None:
        self._revisao("0001_antiga.py", SEM_DOWN)
        base = self._commit()
        self._revisao(f"{NOVA}_nova.py", SEM_DOWN)
        self._commit()
        achados = migracoes.verificar(self.raiz, base)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(f"{NOVA}_nova.py: falta `fase", achados[0])
        # A mesma árvore, medida a partir do commit que já tem a nova: nada é novo.
        self.assertEqual(migracoes.verificar(self.raiz, "HEAD"), [])

    def test_mede_desde_o_antepassado_comum_e_nao_desde_a_ponta_da_base(self) -> None:
        # A base andou depois de o ramo sair: a revisão que ela ganhou não é do ramo,
        # e a do ramo continua nova (`base...HEAD`, três pontos).
        ramo = self._git("rev-parse", "--abbrev-ref", "HEAD")
        self._git("checkout", "-q", "-b", "outra")
        self._revisao("0050_da_base.py", SEM_DOWN)
        base = self._commit()
        self._git("checkout", "-q", ramo)
        self._revisao(f"{NOVA}_do_ramo.py", SEM_DOWN)
        self._commit()
        achados = migracoes.verificar(self.raiz, base)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("_do_ramo.py", achados[0])

    def test_renomeada_conta_como_nova(self) -> None:
        self._revisao("0001_antiga.py", SEM_DOWN)
        base = self._commit()
        self._git("mv", str(self.pasta / "0001_antiga.py"), str(self.pasta / f"{NOVA}_nova.py"))
        self._commit()
        self._um_achado_contra(base, f"{NOVA}_nova.py: falta `fase")

    def test_nome_fora_do_ascii_e_com_espaco_conta_como_novo(self) -> None:
        # Sem `-z`, o git citava «"db/.../0102_migra\\303\\247\\303\\243o.py"» e a revisão escapava.
        for nome in (f"{NOVA}_migração.py", f"{NOVA}_com espaço.py"):
            with self.subTest(nome=nome):
                self._revisao(nome, SEM_DOWN)
                self._commit()
                self.assertIn(nome, migracoes.novas(self.raiz, self.base))

    def test_so_a_pasta_das_revisoes_e_so_o_nivel_dela(self) -> None:
        (self.pasta / "sub").mkdir()
        (self.pasta / "sub" / f"{NOVA}_funda.py").write_text(SEM_DOWN, encoding="utf-8")
        (self.raiz / f"{NOVA}_fora.py").write_text(SEM_DOWN, encoding="utf-8")
        self._commit()
        self.assertEqual(migracoes.novas(self.raiz, self.base), set())

    def test_por_commitar_nao_conta_como_nova(self) -> None:
        # O que se mede é o que o git tem no HEAD: no CI tudo está commitado.
        self._revisao(f"{NOVA}_solta.py", SEM_DOWN)
        self.assertEqual(migracoes.verificar(self.raiz, self.base), [])

    def test_base_que_nao_se_resolve_falha_fechada(self) -> None:
        for base in ("", "0" * 40, "nao-existe", "--all", "HEAD~5"):
            with self.subTest(base=base):
                with self.assertRaises(ValueError):
                    migracoes.verificar(self.raiz, base)

    def test_base_sem_antepassado_comum_falha_fechada(self) -> None:
        self._git("checkout", "-q", "--orphan", "orfa")
        self._git("rm", "-rq", "--cached", ".")
        self._git("commit", "-q", "--allow-empty", "-m", "orfa")
        orfa = self._git("rev-parse", "HEAD")
        self._git("checkout", "-q", "-f", self.base)
        with self.assertRaises(ValueError):
            migracoes.verificar(self.raiz, orfa)

    def test_fora_de_um_repositorio_falha_fechada(self) -> None:
        with tempfile.TemporaryDirectory() as outra:
            (Path(outra) / migracoes.PASTA).mkdir(parents=True)
            with self.assertRaises(ValueError):
                migracoes.verificar(Path(outra), "HEAD")

    def _um_achado_contra(self, base: str, contem: str) -> None:
        achados = migracoes.verificar(self.raiz, base)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(contem, achados[0])


class TestArvoreReal(unittest.TestCase):
    def test_a_arvore_do_repositorio_esta_conforme(self) -> None:
        # Sem revisões, os zero achados não provavam nada. Contra o próprio HEAD nada é
        # novo: o que se confere aqui é o nome e a leitura de todas.
        self.assertTrue(any((RAIZ / "db" / "migrations" / "versions").glob("0001_*.py")))
        self.assertEqual(migracoes.verificar(RAIZ, "HEAD"), [])


if __name__ == "__main__":
    unittest.main()
