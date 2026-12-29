"""A lista da abertura (KAM-594): numa árvore pequena, e as dependências contra o código que as recusa.

A lista a sério só se confere no que o código já recusa. Que ela esteja completa di-lo o comando, à mão: um ensaio
que falhasse com um ticket novo por classificar bloqueava pelo gate 4 o que é decisão do fundador bloquear.
"""

import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path

from k3s_staging import lint
from kamba_yaml import load_file
from paridade import abertura, cli

RAIZ = Path(__file__).resolve().parents[3]
TABELA = """version: 1

funcoes:
  - id: menu
    nome: "O menu"
    abre: primeira_loja
    pede:
      - escolhas
    falta:
      - "textos"
  - id: escolhas
    nome: "As escolhas"
    abre: primeira_loja
  - id: base
    nome: "Já ligada nos dois"
    abre: primeira_loja
  - id: mapa
    nome: "O mapa"
    abre: depois
    pede:
      - base
    falta:
      - "medicao KAM-101"
antes_de_abrir:
  - KAM-102
nao_trava:
  - ticket: KAM-103
    razao: "Só conta com outra coisa."

diferencas:
  - eixo: variavel
    nomes:
      - "agr:MENU"
    difere: só em staging
    funcao: menu
    estado: em_falta
    razao: x
    credor: KAM-101
  - eixo: variavel
    nomes:
      - "agr:ESCOLHAS"
    difere: só em staging
    funcao: escolhas
    estado: em_falta
    razao: x
    credor: KAM-101
  - eixo: variavel
    nomes:
      - "agr:MAPA"
    difere: só em staging
    funcao: mapa
    estado: em_falta
    razao: x
    credor: KAM-101
"""
ABERTO, FECHADO = "- [x] Um.\n- [ ] Dois.\n", "- [x] Um.\n"


class Caso(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.tabela(TABELA)
        self.ticket("KAM-101", ABERTO)
        self.ticket("KAM-102", "**Obrigatória antes da primeira loja.**\n" + ABERTO)
        self.ticket("KAM-103", "É obrigatório antes de ligar outra coisa.\n" + ABERTO)
        self.ticket("KAM-104", "Não é obrigatório antes de produção.\n" + ABERTO)
        self.ticket("KAM-105", "Obrigatório antes de produção.\n" + FECHADO)

    def tabela(self, texto):
        (self.raiz / "infra").mkdir(exist_ok=True)
        (self.raiz / cli.TABELA).write_text(texto, encoding="utf-8")

    def ticket(self, numero, corpo):
        pasta = self.raiz / "specs/tickets"
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / f"{numero}.md").write_text(f"## {numero} — O título\n\n{corpo}", encoding="utf-8")

    def correr(self, *ligar):
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            codigo = cli.main(["--root", str(self.raiz), "abertura", *ligar])
        return codigo, saida.getvalue()

    def recusa(self, texto, *ligar):
        codigo, saida = self.correr(*ligar)
        self.assertEqual(codigo, 1, saida)
        self.assertIn(texto, saida)


class Lista(Caso):
    def test_por_ordem_com_o_que_falta_a_cada_uma(self):
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0, saida)
        self.assertIn("| 1 | `escolhas` | As escolhas | — | só a ordem do fundador |", saida)
        self.assertIn("| 2 | `menu` | O menu | `escolhas` | textos por aprovar |", saida)
        self.assertIn("1 de 2 só esperam pela ordem do fundador.", saida)
        self.assertIn("| KAM-102 | O título | 1 |", saida)
        # O que já está igual nos dois lados não se volta a ligar.
        self.assertNotIn("Já ligada nos dois", saida)

    def test_uma_diferenca_sem_funcao(self):
        self.tabela(TABELA.replace("    funcao: mapa\n", ""))
        self.recusa("entrada 3 (agr:MAPA): em falta e sem `funcao`")

    def test_uma_condicao_cujo_ticket_fechou(self):
        self.ticket("KAM-101", FECHADO)
        self.recusa("função `mapa`: «medicao KAM-101»: o KAM-101 está fechado")

    def test_um_ticket_obrigatorio_que_a_lista_nao_nomeia(self):
        self.ticket("KAM-106", "É **obrigatória antes da primeira loja**.\n" + ABERTO)
        self.recusa("KAM-106: diz que é obrigatório")

    def test_uma_medicao_por_fazer_sem_ticket_aberto_nao_passa_por_pronta(self):
        self.tabela(TABELA.replace('"textos"', '"medicao"'))
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0, saida)
        self.assertIn("medição em `staging`, sem ticket aberto", saida)
        self.assertIn("1 de 2 só esperam", saida)

    def test_um_ticket_que_nao_existe_e_uma_condicao_que_nao_e(self):
        self.tabela(TABELA.replace("  - KAM-102\n", "  - KAM-109\n").replace('"textos"', '"talvez"'))
        codigo, saida = self.correr()
        self.assertEqual(codigo, 1)
        self.assertIn("o KAM-109 não existe", saida)
        self.assertIn("«talvez» não é uma condição", saida)

    def test_a_primeira_loja_nao_depende_do_que_fica_para_depois(self):
        self.tabela(TABELA.replace("      - escolhas\n", "      - mapa\n"))
        self.recusa("função `menu`: é da primeira loja, e pede `mapa`, que não é")

    def test_ligada_em_producao_sem_a_que_pede(self):
        self.tabela(TABELA.replace('    falta:\n      - "textos"\n', "").replace("    funcao: menu\n", "    funcao: escolhas\n"))
        self.recusa("função `menu`: está ligada em produção, e pede `escolhas`, que não está")

    def test_desligada_nos_dois_lados_nao_passa_por_ligada(self):
        self.tabela(TABELA.replace("""    nome: "Já ligada nos dois"
    abre: primeira_loja
""", """    nome: "Já ligada nos dois"
    abre: primeira_loja
    falta:
      - "chave KAM-101"
"""))
        self.recusa("`mapa` pede `base`, que não está na combinação", "--ligar", "mapa")

    def test_um_circulo_diz_se(self):
        self.tabela(TABELA.replace('    nome: "As escolhas"\n    abre: primeira_loja\n',
                                   '    nome: "As escolhas"\n    abre: primeira_loja\n    pede:\n      - menu\n'))
        codigo, saida = self.correr()
        self.assertEqual(codigo, 2)
        self.assertIn("pedem-se em círculo", saida)

    def test_o_que_nao_se_le_sai_com_dois(self):
        self.tabela("version: 1\ndiferencas: []\n")
        self.assertEqual(self.correr()[0], 2)


class Combinacao(Caso):
    def test_valida_e_pela_ordem_certa(self):
        codigo, saida = self.correr("--ligar", "menu,escolhas")
        self.assertEqual(codigo, 0, saida)
        self.assertLess(saida.index("`escolhas` | As"), saida.index("`menu` | O"))

    def test_o_que_ja_esta_ligado_conta(self):
        self.assertEqual(self.correr("--ligar", "mapa")[0], 0)

    def test_sem_a_dependencia_recusa_e_diz_qual(self):
        self.recusa("`menu` pede `escolhas`, que não está na combinação", "--ligar", "menu")

    def test_sem_nenhuma_nao_diz_que_sim(self):
        self.assertEqual(self.correr("--ligar", " , ")[0], 2)

    def test_uma_que_nao_existe(self):
        self.recusa("`nada` não é uma função", "--ligar", "nada")


class ContraOCodigo(unittest.TestCase):
    """Cada recusa que o código já faz está na lista. Sem isto, a lista dizia que sim e o processo não arrancava."""

    @classmethod
    def setUpClass(cls):
        cls.dados = load_file(RAIZ / abertura.TABELA)
        cls.funcao_de = {n: d["funcao"] for d in cls.dados["diferencas"] if "funcao" in d for n in d["nomes"]}
        cls.na_tabela = {n for d in cls.dados["diferencas"] for n in d["nomes"]}
        cls.pede = {f["id"]: set(f.get("pede") or ()) for f in cls.dados["funcoes"]}

    def alcanca(self, de: str) -> set[str]:
        vistas, por_ver = set(), [de]
        while por_ver:
            f = por_ver.pop()
            if f not in vistas:
                vistas.add(f)
                por_ver += self.pede[f]
        return vistas

    def exige(self, uma: str, outra: str) -> None:
        # Uma que já saiu da tabela está ligada nos dois lados, e não há o que conferir. Uma que lá está sem `funcao`
        # escondia a dependência: foi assim que a identidade do `com` ficou de fora.
        for nome in (uma, outra):
            self.assertTrue(nome not in self.na_tabela or nome in self.funcao_de, f"{nome}: na tabela e sem `funcao`")
        if uma in self.funcao_de and outra in self.funcao_de:
            self.assertIn(self.funcao_de[outra], self.alcanca(self.funcao_de[uma]), f"{uma} pede {outra}")

    def test_o_com_recusa_arrancar(self):
        texto = (RAIZ / "services/com/src/server.ts").read_text(encoding="utf-8")
        nomes = dict(re.findall(r'(BANDEIRA_\w+) = "(COM_\w+)"', texto))
        pares = re.findall(r"`\$\{(BANDEIRA_\w+)\}=1 pede \$\{(BANDEIRA_\w+)\}=1`", texto)
        self.assertGreaterEqual(len(pares), 4, "a recusa do `com` mudou de forma, e este ensaio deixou de a ler")
        for uma, outra in pares:
            self.exige(f"com:{nomes[uma]}", f"com:{nomes[outra]}")

    def test_o_check_dos_manifestos(self):
        for flag, pede in lint.PEDE.items():
            donos = [n for n in self.funcao_de if n.split(":")[-1] == flag]
            for dono in donos:
                for servico, variavel in (*pede.get("flags", ()), *pede.get("variaveis", ())):
                    self.exige(dono, f"{servico}:{variavel}")

    def test_o_assistente_cala_a_que_nao_tem_base(self):
        """O AGR não recusa: desliga-a em silêncio. Os pares leem-se do `__main__.py` e do `apoio.py`."""
        principal = (RAIZ / "services/agr/src/kamba_agr/__main__.py").read_text(encoding="utf-8")
        apoio = (RAIZ / "services/agr/src/kamba_agr/verticais/vendedor/apoio.py").read_text(encoding="utf-8")
        for prova, texto in (
            ("pontos = carrinho_com_escolhas and", principal), ("meios = carrinho_com_escolhas and", principal),
            ("revisao = carrinho_com_escolhas and", principal), ("incompletos = numerario and", principal),
            ("if not (self.jornada and self.tradutor):", apoio), ("if self.fichas is None:", apoio),
            ("if not (self.jornada and self.tradutor and self.varias_linhas):", apoio),
        ):
            self.assertIn(prova, texto, "a regra mudou no AGR: revê os pares deste ensaio")
        escolhas = ("KAMBA_JORNADA_DO_VENDEDOR", "KAMBA_TRADUTOR_DE_ESCOLHAS")
        carrinho = (*escolhas, "KAMBA_CARRINHO_DE_VARIAS_LINHAS")
        filtros = ("KAMBA_FILTROS_DA_PESQUISA",)
        for uma, outras in {
            "KAMBA_PONTOS_DE_LEVANTAMENTO": carrinho, "KAMBA_MEIOS_DE_PAGAMENTO": carrinho,
            "KAMBA_REVISAO_DA_ENCOMENDA": carrinho, "KAMBA_ENTREGA_AO_DOMICILIO": carrinho,
            "KAMBA_SUGESTOES": (*carrinho, *filtros), "KAMBA_MENU_DE_ENTRADA": escolhas,
            "KAMBA_AJUDA_NA_PESQUISA": (*escolhas, *filtros), "KAMBA_PESQUISA_POR_DESCRICAO": filtros,
            "KAMBA_CODIGO_DO_ARTIGO": ("KAMBA_AJUDA_NA_PESQUISA",), "KAMBA_FICHA_DO_PRODUTO": escolhas,
            "KAMBA_VARIANTES": ("KAMBA_FICHA_DO_PRODUTO",), "KAMBA_PAGAMENTOS_INCOMPLETOS": ("KAMBA_NUMERARIO",),
            "KAMBA_CARRINHO_GUARDADO": ("KAMBA_CARRINHO_DE_VARIAS_LINHAS",),
            "KAMBA_COPIA_DOS_DADOS": ("KAMBA_IDENTIFICACAO_DO_CLIENTE",),
        }.items():
            for outra in outras:
                self.exige(f"agr:{uma}", f"agr:{outra}")

    def test_o_que_so_se_ve_a_vender(self):
        """Pares que nenhum processo recusa: a função liga-se, e falha com o cliente. Lidos no código e nos tickets."""
        for uma, outra, porque in (
            ("revisao", "numerario", "sem ela o prazo diz-se e nada expira (KAM-398, `expiracao.ts`)"),
            ("identificacao", "identidade_nas_vendas", "sem ela a encomenda acaba em UPSTREAM_DOWN (`clientes/dados.ts`)"),
            ("entrega", "identidade_nas_vendas", "sem ela as moradas não se montam (`server.ts`)"),
            ("cancelar", "devolucoes", "o reembolso pedido não abre caso (`payments/reembolsos.ts`)"),
            ("gestao", "devolucoes", "a correcção depois de paga usa o caso do KAM-404"),
            ("preparacao", "devolucoes", "«Pedir reembolso» num artigo em falta (KAM-406)"),
            ("meios", "definicoes", "é lá que a loja liga o numerário (KAM-400)"),
            ("meios", "comprovativos", "a página do IBAN é dessa flag, e sem IBAN não há transferência (KAM-402)"),
            ("saida", "preparacao", "só sai o que está pronto (KAM-408)"),
            ("menu", "incompletos", "retoma o pagamento a meio (KAM-383)"),
            ("avisos_fora_das_24h", "incompletos", "um dos treze avisos só existe com ela (KAM-553)"),
            ("ficha", "reler_conteudos", "senão a ficha fica com as regras velhas (KAM-499)"),
            ("paginas", "jornada", "a lista é da jornada"),
        ):
            with self.subTest(uma=uma, outra=outra):
                self.assertIn(outra, self.alcanca(uma), porque)


if __name__ == "__main__":
    unittest.main()
