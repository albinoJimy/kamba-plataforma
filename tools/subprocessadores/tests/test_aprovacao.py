"""A aprovacao do mapa e a unica fonte da referencia que a activacao le (KAM-513)."""

from __future__ import annotations

import datetime as dt
import re

from kamba_core.destinos.golive import FORMA_DO_MAPA
from subprocessadores import aprovacao, documentos
from subprocessadores.inventario import InventarioInvalido, ler
from subprocessadores.tests.test_cli import RAIZ, Base

HOJE = dt.date(2027, 1, 15)
OUTRA = "1.0+ba9876543210"


def ficheiro(
    versao: str, papeis: tuple[str, ...] = aprovacao.PAPEIS, data: str = '"2027-01-15"', outras: dict[str, str] | None = None
) -> str:
    linhas = "".join(
        f'  - papel: {p}\n    versao: "{(outras or {}).get(p, versao)}"\n    data: {data}\n' for p in papeis
    )
    return "version: 1\naprovacoes:" + ("\n" + linhas if linhas else " []\n")


class TestAprovacao(Base):
    def setUp(self) -> None:
        super().setUp()
        self.viva = ler(self.raiz).versao_do_mapa()

    def escrever(self, texto: str) -> None:
        (self.raiz / aprovacao.CAMINHO).write_text(texto, encoding="utf-8")

    def ler(self, texto: str) -> aprovacao.Aprovacao:
        self.escrever(texto)
        return aprovacao.ler(self.raiz, HOJE)

    def gerado(self) -> str:
        return (self.raiz / aprovacao.CAMINHO_GERADO).read_text(encoding="utf-8")

    def test_um_mapa_gerado_e_por_aprovar_nao_da_referencia(self) -> None:
        self.escrever(ficheiro(self.viva, ()))
        _, saida, _ = self.correr()
        self.assertTrue((self.raiz / documentos.CAMINHO_MAPA).is_file())
        self.assertIn("aprovada: null,", self.gerado())
        self.assertIn(f'viva: "{self.viva}",', self.gerado())
        self.assertIn("mapa por aprovar", self.correr("--check")[1])

    def test_com_os_quatro_papeis_a_referencia_e_a_versao_aprovada(self) -> None:
        a = self.ler(ficheiro(self.viva))
        self.assertEqual((a.referencia, aprovacao.estado(a, self.viva)), (self.viva, "mapa aprovado"))
        self.assertIn(f'aprovada: "{self.viva}",', aprovacao.gerado(a, self.viva))

    def test_sem_um_dos_papeis_nao_ha_referencia(self) -> None:
        for falta in aprovacao.PAPEIS:
            a = self.ler(ficheiro(self.viva, tuple(p for p in aprovacao.PAPEIS if p != falta)))
            self.assertIsNone(a.referencia, falta)
            self.assertIn(falta, aprovacao.estado(a, self.viva))
            self.assertIn("aprovada: null,", aprovacao.gerado(a, self.viva))

    def test_uma_assinatura_dada_a_outra_versao_nao_vale_por_esta(self) -> None:
        for papel in aprovacao.PAPEIS:
            a = self.ler(ficheiro(self.viva, outras={papel: OUTRA}))
            self.assertIsNone(a.referencia, papel)
            self.assertIn("versoes diferentes", aprovacao.estado(a, self.viva))

    def test_a_aprovacao_de_outra_versao_vai_como_esta_e_o_gate_compara(self) -> None:
        a = self.ler(ficheiro(OUTRA))
        self.assertIn(f'aprovada: "{OUTRA}",\n  viva: "{self.viva}"', aprovacao.gerado(a, self.viva))
        self.assertIn("ja nao e a viva", aprovacao.estado(a, self.viva))

    def test_o_que_nao_se_percebe_nao_e_uma_aprovacao(self) -> None:
        bom = ficheiro(self.viva)
        for nome, texto in {
            "uma versao para o ficheiro inteiro": bom + f'versao: "{self.viva}"\n',
            "versao que nao identifica conteudo": ficheiro("ultima"),
            "versao com lixo no fim": ficheiro(self.viva + "a"),
            "papel desconhecido": ficheiro(self.viva, (*aprovacao.PAPEIS, "estagiario")),
            "papel repetido": ficheiro(self.viva, (*aprovacao.PAPEIS, aprovacao.PAPEIS[0])),
            "data futura": ficheiro(self.viva, data='"2027-01-16"'),
            "data impossivel": ficheiro(self.viva, data='"2027-02-30"'),
            "data noutra forma": ficheiro(self.viva, data='"20270115"'),
            "sem data": ficheiro(self.viva, data="null"),
            "campo a mais": bom + "nota: aprovado por telefone\n",
            "outra versao do formato": bom.replace("version: 1", "version: 2"),
        }.items():
            with self.subTest(nome), self.assertRaises(InventarioInvalido):
                self.ler(texto)

    def test_sem_o_ficheiro_ou_com_ele_estragado_sai_com_dois(self) -> None:
        self.escrever(ficheiro("ultima"))
        self.assertEqual(self.correr("--check")[0], 2)
        (self.raiz / aprovacao.CAMINHO).unlink()
        self.assertEqual(self.correr("--check")[0], 2)

    def test_o_gerado_escrito_a_mao_e_recusado(self) -> None:
        """Por a versao no modulo sem a aprovacao no ficheiro nao passa no gate 2."""
        self.correr()
        (self.raiz / aprovacao.CAMINHO_GERADO).write_text(
            re.sub(r"aprovada: [^,]+", f'aprovada: "{OUTRA}"', self.gerado()), encoding="utf-8"
        )
        codigo, _, erro = self.correr("--check")
        self.assertEqual(codigo, 1)
        self.assertIn(aprovacao.CAMINHO_GERADO, erro)

    def test_mudar_o_inventario_muda_a_viva_e_nao_a_aprovada(self) -> None:
        self.escrever(ficheiro(self.viva, data='"2026-12-27"'))
        caminho = self.raiz / "gov/subprocessadores.yaml"
        caminho.write_text(caminho.read_text(encoding="utf-8").replace("Doppler", "Outro"), encoding="utf-8")
        self.correr()
        self.assertIn(f'aprovada: "{self.viva}"', self.gerado())
        self.assertNotIn(f'viva: "{self.viva}"', self.gerado())

    def test_os_papeis_sao_os_da_tabela_do_mapa_e_a_forma_e_a_do_gate(self) -> None:
        texto = (RAIZ / "docs/tecnica/evidencia/validacao/Mapa_Tratamentos_v1.md").read_text(encoding="utf-8")
        tabela = texto.split("## 6. Tabela de aprovação")[1].split("---\n\n")[0]
        self.assertEqual(
            [linha.split("|")[1].split("(")[0].strip() for linha in tabela.splitlines() if linha.startswith("| ")][1:],
            ["Responsável de Segurança", "Arquitecto de Plataforma", "Responsável de Produto", "Advogado externo"],
        )
        self.assertEqual(len(aprovacao.PAPEIS), 4)
        self.assertEqual(f"^{aprovacao.FORMA_DO_MAPA.pattern}$", FORMA_DO_MAPA.pattern)
