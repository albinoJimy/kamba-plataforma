"""A linha de comando, e a cablagem no `Makefile`.

Os codigos de saida sao a parte que mais importa: 2 e «nao se conseguiu
verificar» e nunca pode parecer verde. E a licao do `db/correr_suite.py` — num
gate, saltar e falhar — e a do `lint_arch` sem `check`, que saia com 2 e passava
por distraccao.
"""

from __future__ import annotations

import inspect
import io
import re
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ordem_dos_ensaios import canario
from ordem_dos_ensaios import cli
from ordem_dos_ensaios.cli import main

ROOT = Path(__file__).resolve().parents[3]
MAKEFILE = ROOT / 'Makefile'


def _correr(argv: list[str]) -> tuple[int, str, str]:
    fora, erro = io.StringIO(), io.StringIO()
    with redirect_stdout(fora), redirect_stderr(erro):
        codigo = main(argv)
    return codigo, fora.getvalue(), erro.getvalue()


class TestCheck(unittest.TestCase):
    def test_uma_suite_independente_da_ordem_passa(self) -> None:
        codigo, fora, _ = _correr(
            [
                '--root',
                str(canario.FIXTURES),
                'check',
                '--suite',
                'independente',
                '--padrao',
                canario.PADRAO,
                '--nome',
                'fixture independente',
            ]
        )
        self.assertEqual(codigo, 0)
        self.assertIn('0 mudancas de resultado', fora)

    def test_uma_suite_dependente_da_ordem_falha_com_1(self) -> None:
        codigo, _, erro = _correr(
            [
                '--root',
                str(canario.FIXTURES),
                'check',
                '--suite',
                'dependente',
                '--padrao',
                canario.PADRAO,
            ]
        )
        self.assertEqual(codigo, 1)
        self.assertIn('vermelho(s) na inversa', erro)
        self.assertIn('test_o_registo_comeca_vazio', erro)
        self.assertIn('a unica coisa que difere entre elas e a ordem', erro)

    def test_a_queixa_nomeia_o_remedio(self) -> None:
        """Quem ve o portao vermelho tem de saber o que fazer com ele."""
        _, _, erro = _correr(
            [
                '--root',
                str(canario.FIXTURES),
                'check',
                '--suite',
                'dependente',
                '--padrao',
                canario.PADRAO,
            ]
        )
        self.assertIn('reposto por quem o suja', erro)

    def test_uma_suite_que_nao_existe_sai_com_2(self) -> None:
        codigo, _, erro = _correr(
            ['--root', str(ROOT), 'check', '--suite', 'nao/existe']
        )
        self.assertEqual(codigo, 2)
        self.assertIn('nao existe', erro)

    def test_uma_pasta_sem_testes_sai_com_2(self) -> None:
        """Zero testes descobertos e «nao verificou», nunca «esta limpo»."""
        codigo, _, erro = _correr(
            ['--root', str(ROOT / 'tools'), 'check', '--suite', 'requirements']
        )
        self.assertEqual(codigo, 2)
        self.assertIn('nenhum teste', erro)


class TestAsDuasOrdens(unittest.TestCase):
    def test_as_duas_ordens_correm_em_processos_proprios(self) -> None:
        """O `check` corre as duas, e cada uma noutro processo.

        A primeira versao corria so a inversa e dava a de omissao por verde
        porque o `coverage-python` a exige antes. Isso nao media a ordem: as
        duas passagens diferiam no rastreador do `coverage` e nao so na ordem.
        Este caso prende as duas metades — que sao duas, e que sao `run` de um
        `sys.executable` e nao chamadas em processo.
        """
        chamadas = []
        original = cli._correr_fora

        def espiar(start_dir, topo, padrao, ordem):
            chamadas.append(ordem)
            return original(start_dir, topo, padrao, ordem)

        self.addCleanup(setattr, cli, '_correr_fora', original)
        cli._correr_fora = espiar
        codigo, _, _ = _correr(
            [
                '--root',
                str(canario.FIXTURES),
                'check',
                '--suite',
                'independente',
                '--padrao',
                canario.PADRAO,
            ]
        )
        self.assertEqual(codigo, 0)
        self.assertEqual(chamadas, ['normal', 'inversa'])

    def test_o_filho_e_um_processo_e_nao_uma_chamada(self) -> None:
        fonte = inspect.getsource(cli._correr_fora)
        self.assertIn('subprocess.run', fonte)
        self.assertIn('sys.executable', fonte)
        self.assertIn('timeout=TECTO_SEGUNDOS', fonte)


class TestOCheckDistingueOsTresAchados(unittest.TestCase):
    """Um teste quebrado nao e um teste dependente da ordem.

    E a distincao que a primeira versao deste portao nao fazia, e o motivo pelo
    qual ele passou a correr as duas ordens: com uma passagem so, um vermelho
    era atribuido a ordem sem nada o provar.
    """

    def correr(self, pasta: str) -> tuple[int, str, str]:
        return _correr(
            [
                '--root',
                str(canario.FIXTURES),
                'check',
                '--suite',
                pasta,
                '--padrao',
                canario.PADRAO,
            ]
        )

    def test_vermelho_nas_duas_ordens_nao_e_dependencia_de_ordem(self) -> None:
        codigo, _, erro = self.correr('vermelha')
        self.assertEqual(codigo, 1)
        self.assertIn('vermelho(s) nas **duas** ordens', erro)
        self.assertIn('Nao e dependencia de ordem', erro)
        self.assertIn('coverage-python', erro)
        self.assertNotIn('acidente da ordem de carregamento', erro)

    def test_a_queixa_da_ordem_nao_aparece_para_um_teste_quebrado(self) -> None:
        _, _, erro = self.correr('vermelha')
        self.assertNotIn('reposto por quem o suja', erro)


class TestCanario(unittest.TestCase):
    def test_o_canario_do_repositorio_passa(self) -> None:
        codigo, fora, erro = _correr(['canario'])
        self.assertEqual(codigo, 0, erro)
        self.assertIn('2 de 2 casos conforme', fora)


class TestCablagemNoMakefile(unittest.TestCase):
    """O portao so e portao se o *gate* 4 o correr.

    Nao se corre o `make` aqui — a maquina de execucao pode nao o ter, e nao o
    tem — pelo que se verifica o texto, no padrao de
    `tools/lint_arch/tests/test_makefile.py`.
    """

    def setUp(self) -> None:
        self.texto = MAKEFILE.read_text(encoding='utf-8')

    def _receita_do_ci_4(self) -> str:
        receita = self.texto[self.texto.index('\nci-4:') :]
        return receita[: receita.index('\n\n')]

    def test_o_ci_4_corre_este_alvo(self) -> None:
        self.assertIn('$(MAKE) ordem-dos-ensaios', self._receita_do_ci_4())

    def test_corre_ao_mesmo_tempo_que_o_coverage_python(self) -> None:
        """KAM-311: em segundo plano, lancado **antes** do `coverage-python`.

        O `check` mede as duas ordens por si e nao le nada do
        `coverage-python`, pelo que a serie so custava tempo (~467 s no
        *gate* de referencia do KAM-307). Os dois deixam de ser pre-requisitos
        do `ci-4`: como pre-requisitos, o `make` sem `-j` do CI corria-os em
        serie.
        """
        receita = self._receita_do_ci_4()
        pre = re.search(r'^ci-4:(.*)$', self.texto, flags=re.MULTILINE).group(1).split()
        self.assertNotIn('ordem-dos-ensaios', pre)
        self.assertNotIn('coverage-python', pre)
        self.assertRegex(receita, r'\$\(MAKE\) ordem-dos-ensaios >"\$\$registo" 2>&1 &')
        self.assertLess(
            receita.index('$(MAKE) ordem-dos-ensaios'),
            receita.index('$(MAKE) coverage-python'),
        )

    def test_um_vermelho_de_qualquer_um_falha_e_o_gate_espera_pelos_dois(self) -> None:
        """O `wait` vem depois do `coverage-python` e antes do `coverage_gate`.

        Sem o `wait`, um vermelho do `ordem-dos-ensaios` em segundo plano
        perdia-se e o *gate* ficava verde; e o `|| cobertura=$$?` impede que o
        `-e` da receita saia antes de esperar e de imprimir o registo.
        """
        receita = self._receita_do_ci_4()
        self.assertIn('cobertura=0; $(MAKE) coverage-python || cobertura=$$?', receita)
        self.assertIn('wait $$ordem || estado_ordem=$$?', receita)
        self.assertLess(receita.index('coverage-python ||'), receita.index('wait $$ordem'))
        self.assertLess(receita.index('wait $$ordem'), receita.index('cat "$$registo"'))
        self.assertIn(
            'if [ "$$cobertura" != "0" ] || [ "$$estado_ordem" != "0" ]; then exit 1; fi',
            receita,
        )
        self.assertLess(receita.index('wait $$ordem'), receita.index('coverage_gate.py'))

    def test_o_alvo_existe_e_esta_em_phony(self) -> None:
        self.assertRegex(self.texto, r'(?m)^ordem-dos-ensaios:')
        bloco = self.texto[self.texto.index('.PHONY:') :]
        bloco = bloco[: bloco.index('\n\n')]
        self.assertIn('ordem-dos-ensaios', bloco.split())

    def test_o_alvo_corre_o_canario_antes_das_suites(self) -> None:
        receita = self.texto[self.texto.index('\nordem-dos-ensaios:') :]
        receita = receita[: receita.index('\n\n')]
        self.assertLess(
            receita.index('canario'),
            receita.index('check'),
            'nao vale correr as suites para provar uma propriedade cujo '
            'verificador nao se provou',
        )

    def test_as_suites_cobertas_sao_as_declaradas(self) -> None:
        receita = self.texto[self.texto.index('\nordem-dos-ensaios:') :]
        receita = receita[: receita.index('\n\n')]
        self.assertEqual(
            set(re.findall(r'--suite (\S+)', receita)),
            {'libs/py-core/tests', 'services/agr/tests'},
            'as suites cobertas mudaram; o bloco do KAM-173 declara quais sao '
            'e porque as outras ficam de fora',
        )
