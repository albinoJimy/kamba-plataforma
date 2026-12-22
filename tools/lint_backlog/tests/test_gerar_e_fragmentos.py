"""KAM-419: as contagens geradas (`sync`) e os fragmentos de versao.

As contagens: correr o `sync` duas vezes nao muda nada, e partir de um §4 que
cresceu actualiza todas as copias — §1, §3.1, TOTAL, `README.md` e a prosa do
EPIC-07 —, com o `check` a dizer «corre `make backlog-sync`» antes e conforme
depois.

Os fragmentos: um bom passa, e cada campo partido da o seu achado. A tabela
congelada recusa linhas novas.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lint_backlog import gerar
from lint_backlog.cli import main, verificar
from lint_backlog.tests.conjunto import Conjunto, Ticket, kam

MINIMO = 1
HOJE = datetime.date(2026, 10, 20)
#: A prosa do EPIC-07 vive, na *fixture*, fora de `specs/EPIC-*.md`: um epic sem
#: tickets nao e um epic que o gate saiba ler, e o que se mede aqui e a frase.
EPIC_07 = 'docs/nota-do-epic-07.md'


def _escrever(pasta: Path, rel: str, texto: str) -> None:
    caminho = pasta / rel
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(texto.encode('utf-8'))


class Base(unittest.TestCase):
    def escrever(self, conjunto: Conjunto) -> Path:
        pasta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pasta, True)
        conjunto.escrever(pasta)
        return pasta

    def achados(self, pasta: Path) -> list[str]:
        return verificar(pasta, minimo=MINIMO, hoje=HOJE).achados


class TestSync(Base):
    def setUp(self) -> None:
        trocar = mock.patch.object(gerar, 'EPIC_07', EPIC_07)
        trocar.start()
        self.addCleanup(trocar.stop)

    def conjunto_atrasado(self) -> Conjunto:
        """O §4 ganhou o 6 no EPIC-02; as copias ainda dizem cinco."""
        conjunto = Conjunto()
        conjunto.tickets.append(
            Ticket(6, 2, 'Ticket novo do EPIC-02', tipo='feature'))
        conjunto.quantos_no_proposito = 5
        conjunto.total_declarado = 5
        conjunto.intervalo_total = f'{kam(1)} – {kam(5)}'
        conjunto.quantos_no_inventario = {2: 2}
        conjunto.intervalo_no_inventario = {2: f'{kam(4)} – {kam(5)}'}
        return conjunto

    def com_copias(self, pasta: Path, quantos: int) -> None:
        _escrever(pasta, 'README.md',
                  f'| Backlog mestre ({quantos} tickets) | §4 |\n')
        _escrever(pasta, EPIC_07,
                  f'# Nota\n\nO *backlog* tem {quantos} tickets, e nada mais.\n')

    def test_sobre_o_conjunto_conforme_nao_muda_nada(self) -> None:
        pasta = self.escrever(Conjunto())
        self.com_copias(pasta, 5)
        self.assertEqual(gerar.gerar(pasta), {})

    def test_um_quarto_alterado_actualiza_todas_as_copias(self) -> None:
        pasta = self.escrever(self.conjunto_atrasado())
        self.com_copias(pasta, 5)

        antes = self.achados(pasta)
        divergentes = [a for a in antes if 'make backlog-sync' in a]
        self.assertEqual(
            sorted(a.split(':')[0] for a in divergentes),
            ['README.md', EPIC_07, 'specs/INDICE.md'], antes)

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(['--root', str(pasta), 'sync']), 0)
        self.assertEqual(self.achados(pasta), [])

        indice = (pasta / 'specs/INDICE.md').read_text(encoding='utf-8')
        self.assertIn(f'**6 tickets atómicos ({kam(1)} a {kam(6)})**', indice)
        self.assertIn(f'| **TOTAL** | **{kam(1)} – {kam(6)}** | **6** | — |', indice)
        # O intervalo escrito fica e ganha o que falta no fim.
        self.assertIn(f'| {kam(4)} – {kam(5)}, {kam(6)} | 3 |', indice)
        self.assertIn('Backlog mestre (6 tickets)',
                      (pasta / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('O *backlog* tem 6 tickets',
                      (pasta / EPIC_07).read_text(encoding='utf-8'))

    def test_correr_duas_vezes_nao_muda_nada(self) -> None:
        pasta = self.escrever(self.conjunto_atrasado())
        self.com_copias(pasta, 5)
        primeira = gerar.escrever(pasta)
        self.assertTrue(primeira)
        fotografia = {f: f.read_bytes() for f in pasta.rglob('*.md')}
        self.assertEqual(gerar.escrever(pasta), [])
        self.assertEqual({f: f.read_bytes() for f in pasta.rglob('*.md')},
                         fotografia)

    def test_um_intervalo_que_cobre_a_mais_e_regenerado(self) -> None:
        conjunto = Conjunto()
        conjunto.intervalo_no_inventario = {1: f'{kam(1)} – {kam(4)}'}
        pasta = self.escrever(conjunto)
        gerar.escrever(pasta)
        indice = (pasta / 'specs/INDICE.md').read_text(encoding='utf-8')
        self.assertIn(f'| {kam(1)} – {kam(3)} | 3 |', indice)
        self.assertEqual(self.achados(pasta), [])


class TestCongelada(Base):
    def test_a_tabela_congelada_na_ultima_linha_passa(self) -> None:
        conjunto = Conjunto()
        conjunto.versoes = {'specs/INDICE.md': ['1.0', '1.1']}
        conjunto.cabecalhos = {'specs/INDICE.md': '1.1'}
        conjunto.congelada = {'specs/INDICE.md': '1.1'}
        self.assertEqual(self.achados(self.escrever(conjunto)), [])

    def test_uma_linha_depois_de_congelar_falha(self) -> None:
        conjunto = Conjunto()
        conjunto.versoes = {'specs/INDICE.md': ['1.0', '1.1', '1.2']}
        conjunto.cabecalhos = {'specs/INDICE.md': '1.2'}
        conjunto.congelada = {'specs/INDICE.md': '1.1'}
        achados = self.achados(self.escrever(conjunto))
        self.assertEqual(len(achados), 1, achados)
        self.assertIn('congelado na 1.1, e a tabela nao acaba', achados[0])
        self.assertIn('specs/versoes/specs/INDICE/', achados[0])

    def test_uma_linha_escrita_depois_da_frase_tambem_falha(self) -> None:
        """Fora da tabela, a sequencia nao a ve; a frase de congelamento ve."""
        conjunto = Conjunto()
        conjunto.versoes = {'specs/INDICE.md': ['1.0', '1.1']}
        conjunto.cabecalhos = {'specs/INDICE.md': '1.1'}
        conjunto.congelada = {'specs/INDICE.md': '1.1'}
        pasta = self.escrever(conjunto)
        indice = pasta / 'specs/INDICE.md'
        indice.write_bytes((indice.read_text(encoding='utf-8')
                            + '\n| 1.2 | Dezembro 2026 | Por baixo. | Equipa |\n'
                            ).encode('utf-8'))
        achados = self.achados(pasta)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn('congelado na 1.1', achados[0])

    def test_uma_linha_por_baixo_com_numero_antigo_tambem_falha(self) -> None:
        """A `1.0` por baixo da frase nao sobe o maximo, e conta na mesma."""
        conjunto = Conjunto()
        conjunto.versoes = {'specs/INDICE.md': ['1.0', '1.1']}
        conjunto.cabecalhos = {'specs/INDICE.md': '1.1'}
        conjunto.congelada = {'specs/INDICE.md': '1.1'}
        pasta = self.escrever(conjunto)
        indice = pasta / 'specs/INDICE.md'
        indice.write_bytes((indice.read_text(encoding='utf-8')
                            + '\n| 1.0 | Dezembro 2026 | Por baixo. | Equipa |\n'
                            ).encode('utf-8'))
        self.assertEqual(len(self.achados(pasta)), 1)


class TestFragmentos(Base):
    def setUp(self) -> None:
        conjunto = Conjunto()
        conjunto.congelada = {'specs/INDICE.md': '1.0'}
        self.pasta = self.escrever(conjunto)

    def fragmento(self, nome: str | None = None, documento: str = 'specs/INDICE',
                  cabecalho: str | None = None, corpo: str = 'A emenda.\n') -> str:
        nome = nome or f'{kam(2)}-pipeline.md'
        cabecalho = (cabecalho if cabecalho is not None else
                     f'ticket: {kam(2)}\ndata: 2026-10-19\naprovacao: fundador\n')
        rel = f'specs/versoes/{documento}/{nome}'
        _escrever(self.pasta, rel, f'---\n{cabecalho}---\n\n{corpo}')
        return rel

    def um_achado(self, contem: str) -> None:
        achados = self.achados(self.pasta)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(contem, achados[0])

    def test_um_fragmento_bom_passa_e_dois_do_mesmo_ticket_tambem(self) -> None:
        self.fragmento()
        self.fragmento(nome=f'{kam(2)}-segunda-emenda.md')
        veredicto = verificar(self.pasta, minimo=MINIMO, hoje=HOJE)
        self.assertEqual(veredicto.achados, [])
        self.assertEqual(veredicto.estatisticas['fragmentos'], 2)

    def test_nome_sem_ticket_falha(self) -> None:
        self.fragmento(nome='emenda.md')
        self.um_achado('chama-se `KAM-NNN-<slug>.md`')

    def test_documento_que_nao_congelou_falha(self) -> None:
        self.fragmento(documento='specs/EPIC-01_Fundacoes_Dados')
        self.um_achado('nao tem a tabela de versoes congelada')

    def test_documento_que_nao_existe_falha(self) -> None:
        self.fragmento(documento='specs/NADA')
        self.um_achado('que nao existe')

    def test_ticket_que_nao_esta_no_quarto_falha(self) -> None:
        self.fragmento(nome=f'{kam(9)}-x.md', cabecalho=(
            f'ticket: {kam(9)}\ndata: 2026-10-19\nautor: equipa\n'))
        self.um_achado('nao existe no §4')

    def test_nome_e_campo_ticket_que_discordam_falham(self) -> None:
        self.fragmento(cabecalho=f'ticket: {kam(3)}\ndata: 2026-10-19\nautor: x\n')
        self.um_achado(f'o nome diz {kam(2)}')

    def test_data_no_futuro_ou_mal_escrita_falha(self) -> None:
        self.fragmento(cabecalho=f'ticket: {kam(2)}\ndata: 2026-10-21\nautor: x\n')
        self.um_achado('esta no futuro')
        self.fragmento(cabecalho=f'ticket: {kam(2)}\ndata: 20261019\nautor: x\n')
        self.um_achado('nao e uma data')

    def test_sem_autor_nem_aprovacao_falha(self) -> None:
        self.fragmento(cabecalho=f'ticket: {kam(2)}\ndata: 2026-10-19\n')
        self.um_achado('falta `autor` ou `aprovacao`')

    def test_campo_repetido_falha(self) -> None:
        self.fragmento(cabecalho=(
            f'ticket: {kam(2)}\nticket: {kam(2)}\ndata: 2026-10-19\nautor: x\n'))
        self.um_achado('aparece duas vezes')

    def test_campo_desconhecido_falha(self) -> None:
        self.fragmento(cabecalho=(
            f'ticket: {kam(2)}\ndata: 2026-10-19\nautor: x\nversao: 1.9\n'))
        self.um_achado('campo desconhecido `versao`')

    def test_sem_cabecalho_ou_sem_texto_falha(self) -> None:
        rel = 'specs/versoes/specs/INDICE/' + f'{kam(2)}-sem-cabecalho.md'
        _escrever(self.pasta, rel, 'So texto.\n')
        self.um_achado('falta o cabecalho')
        (self.pasta / rel).unlink()
        self.fragmento(corpo='  \n')
        self.um_achado('nao tem texto de emenda')


if __name__ == '__main__':
    unittest.main()
