"""O ensaio da paridade, sobre uma árvore pequena (KAM-428).

A árvore a sério não se confere aqui: a diferença por explicar entra como aviso, e um
ensaio que falhasse com ela bloqueava pelo gate 4 o que o gate 2 só avisa.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from paridade import cli, descricao

COMPOSE = """services:
  gwy:
    image: x
    environment:
      KAMBA_ENV: {ambiente}
      SEGREDO: ${{SEGREDO:?{ambiente} pede-o ao cofre}}
{mais}networks:
  app:
    internal: true
"""
JOBS = """version: 1
jobs:
  - nome: purga
    estado: agendado
  - nome: particoes
    estado: dentro_de
    job: purga
  - nome: ciclo
    estado: ciclo_proprio
    servico: gwy
  - nome: parado
    estado: por_agendar
    razao: Falta o processo (KAM-079).
"""
TABELA = """version: 1
diferencas:
  - eixo: job
    nomes:
      - purga
      - particoes
    difere: só em staging
    estado: em_falta
    razao: Produção não tem agendador.
    credor: KAM-428
"""


def borda(*rotas: str) -> str:
    linhas = "".join(f"\thandle {r} {{\n\t}}\n" for r in rotas)
    return f"{{\n\tauto_https off\n}}\n:8443 {{\n{linhas}}}\n"


class Caso(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais=""))
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais=""))
        self.escrever(descricao.JOBS_STAGING, JOBS)
        self.escrever(descricao.SUBSCRICOES, "LINHAS = ()\n")
        self.escrever(descricao.BORDA_STAGING, borda("/healthz"))
        self.escrever(descricao.BORDA_PROD, borda("/healthz"))
        self.escrever(cli.TABELA, TABELA)

    def escrever(self, relativo: str, texto: str) -> None:
        destino = self.raiz / relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")

    def correr(self, *argumentos: str) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            codigo = cli.main(["--root", str(self.raiz), *argumentos])
        return codigo, saida.getvalue()

    def acusa(self, texto: str) -> None:
        codigo, saida = self.correr("check")
        self.assertEqual(codigo, 1, saida)
        self.assertIn(texto, saida)
        self.assertIn("1 por explicar", saida)

    def explicar(self, eixo: str, nome: str, difere: str = "só em staging") -> None:
        self.escrever(cli.TABELA, TABELA + (
            f'  - eixo: {eixo}\n    nomes:\n      - "{nome}"\n    difere: {difere}\n    estado: aceite\n    razao: É para ser assim.\n'
        ))


class TestCheck(Caso):
    def test_duas_pilhas_iguais_nao_dao_achado(self):
        """O nome do ambiente e a mensagem de um `:?` diferem sempre, e não são diferença."""
        self.assertEqual(self.correr("check"), (0, "paridade: 0 diferença(s) aceite(s), 2 em falta num dos lados, 0 por explicar\n"))

    def test_um_servico_so_num_dos_lados(self):
        for lado, ambiente, o_que in (
            (descricao.STAGING, "staging", "só em staging"), (descricao.PROD, "prod", "só em produção"),
        ):
            with self.subTest(o_que):
                self.setUp()
                mais = "  pay:\n    image: y\n    environment:\n      PAY_PORT: \"1\"\n"
                self.escrever(lado, COMPOSE.format(ambiente=ambiente, mais=mais))
                self.acusa(f"servico `pay`: {o_que}")  # e só ele: a variável vai com o serviço
                self.explicar("servico", "pay", o_que)
                self.assertEqual(self.correr("check")[0], 0)

    def test_uma_variavel_so_num_dos_lados(self):
        for lado, ambiente, o_que in (
            (descricao.STAGING, "staging", "só em staging"), (descricao.PROD, "prod", "só em produção"),
        ):
            with self.subTest(o_que):
                self.setUp()
                self.escrever(lado, COMPOSE.format(ambiente=ambiente, mais="      KAMBA_FLAG: ligada\n"))
                self.acusa(f"variavel `gwy:KAMBA_FLAG`: {o_que}")

    def test_uma_variavel_com_outro_valor(self):
        """Uma flag ligada num lado e desligada no outro é diferença; o valor não se imprime."""
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais="      KAMBA_FLAG: ligada\n"))
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais="      KAMBA_FLAG: desligada\n"))
        self.acusa("variavel `gwy:KAMBA_FLAG`: valor diferente")
        self.assertNotIn("ligada", self.correr("check")[1])

    def test_a_linha_so_explica_a_diferenca_que_descreve(self):
        """Uma flag aceite só em `staging` que apareça em produção com outro valor volta a avisar."""
        self.explicar("variavel", "gwy:KAMBA_FLAG")
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais="      KAMBA_FLAG: ligada\n"))
        self.assertEqual(self.correr("check")[0], 0)
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais="      KAMBA_FLAG: outra\n"))
        self.acusa("explica outra diferença")
        self.explicar("variavel", "gwy:KAMBA_FLAG", 'valor diferente\n    staging: "ligada"\n    producao: "outra"')
        self.assertEqual(self.correr("check")[0], 0)
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais="      KAMBA_FLAG: terceira\n"))
        self.acusa("explica outra diferença")

    def test_uma_variavel_obrigatoria_so_num_dos_lados(self):
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais="      A: ${A:-}\n"))
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais="      A: ${A:?do cofre}\n"))
        self.acusa("variavel `gwy:A`: valor diferente")

    def test_um_segredo_ou_uma_rede_so_num_dos_lados(self):
        base = COMPOSE.format(ambiente="staging", mais="")
        self.escrever(descricao.STAGING, base.replace("networks:", "    x-segredos:\n      B: ${B:?}\nnetworks:"))
        self.acusa("variavel `gwy:B`: só em staging")
        self.escrever(descricao.STAGING, base + "  outra:\n    internal: true\n")
        self.acusa("rede `outra`: só em staging")

    def test_uma_subscricao_so_num_dos_lados(self):
        """A fonte é uma: só difere se o serviço que a consome faltar num dos lados."""
        self.escrever(descricao.SUBSCRICOES, 'LINHAS = (("com_pagamentos", "order.created", 1, "cobrar", False),)\n')
        mais = "  com-pagamentos:\n    image: y\n"
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais=mais))
        self.explicar("servico", "com-pagamentos")
        self.acusa("subscricao `com_pagamentos:order.created`: só em staging")
        self.escrever(cli.TABELA, TABELA)
        self.escrever(descricao.PROD, COMPOSE.format(ambiente="prod", mais=mais))
        self.assertEqual(self.correr("check")[0], 0)

    def test_uma_rota_ou_o_https_so_num_dos_lados(self):
        self.escrever(descricao.BORDA_STAGING, borda("/healthz", "/hooks/pay/*"))
        self.acusa("rota `/hooks/pay/*`: só em staging")
        self.escrever(descricao.BORDA_STAGING, borda("/healthz"))
        self.escrever(descricao.ENTRADA_STAGING, "spec:\n  tls:\n    - secretName: x\n")
        self.acusa("rota `https`: só em staging")

    def test_as_formas_de_escrever_uma_rota(self):
        for texto, nome in (
            ("\t@x path /nova/*\n", "/nova/*"),
            ("\t@x {\n\t\tpath /nova/*\n\t}\n", "/nova/*"),
            ("\treverse_proxy /nova/* gwy:3000\n", "/nova/*"),
            ("\thandle @sem_caminho {\n\t}\n", "@sem_caminho"),
            ("\ttls interno.crt interno.key\n", "https"),
        ):
            with self.subTest(texto):
                self.escrever(descricao.BORDA_STAGING, borda("/healthz") + texto)
                self.acusa(f"rota `{nome}`: só em staging")

    def test_uma_rota_comentada_nao_conta(self):
        self.escrever(descricao.BORDA_STAGING, borda("/healthz") + "# handle /velha {\n")
        self.assertEqual(self.correr("check")[0], 0)

    def test_uma_linha_que_ja_nao_e_diferenca(self):
        self.explicar("servico", "gwy")
        self.acusa("servico `gwy`: está na infra/paridade.yaml e já não é diferença")

    def test_um_job_novo_e_um_por_agendar_sem_ticket(self):
        self.escrever(descricao.JOBS_STAGING, JOBS + "  - nome: novo\n    estado: agendado\n")
        self.acusa("job `novo`: só em staging")
        self.escrever(descricao.JOBS_STAGING, JOBS.replace(" (KAM-079)", ""))
        self.acusa("job `parado`: por agendar")

    def test_o_agendador_de_producao_conta_quando_existir(self):
        manifesto = 'items:\n  - kind: "CronJob"\n    metadata:\n      name: "purga"\n    spec:\n      schedule: "0 3 * * *"\n'
        self.escrever(cli.TABELA, "version: 1\ndiferencas: []\n")
        self.escrever(descricao.JOBS_PROD, manifesto)
        self.assertEqual(self.correr("check")[0], 0)
        # Descrito e parado não corre, nem o que corre dentro dele.
        self.escrever(descricao.JOBS_PROD, manifesto + "      suspend: true\n")
        saida = self.correr("check")[1]
        for nome in ("purga", "particoes"):
            self.assertIn(f"job `{nome}`: só em staging", saida)

    def test_uma_linha_sem_razao_sem_credor_ou_repetida(self):
        for de, para, texto in (
            ("    razao: Produção não tem agendador.\n", "", "sem `razao`"),
            ("    credor: KAM-428\n", "", "sem `credor`"),
            ("      - particoes\n", "      - particoes\n      - purga\n", "job `purga` repetido"),
            ("eixo: job", "eixo: outro", "quer `eixo`"),
            ("    difere: só em staging\n", "", "quer `difere`"),
            ("difere: só em staging", "difere: valor diferente", "quer `difere`"),
        ):
            with self.subTest(texto):
                self.escrever(cli.TABELA, TABELA.replace(de, para))
                codigo, saida = self.correr("check")
                self.assertEqual(codigo, 1)
                self.assertIn(texto, saida)

    def test_o_aviso_imprime_e_sai_0(self):
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais="      KAMBA_FLAG: ligada\n"))
        codigo, saida = self.correr("check", "--aviso")
        self.assertEqual(codigo, 0)
        self.assertIn("KAMBA_FLAG", saida)
        self.assertIn("AVISO, não bloqueia", saida)

    def test_um_ficheiro_que_nao_se_le_nao_e_uma_pilha_igual(self):
        for relativo, texto in (
            (descricao.PROD, None), (descricao.PROD, "services:\n"), (descricao.BORDA_PROD, ":8443 {\n}\n"),
            (descricao.SUBSCRICOES, "OUTRO = ()\n"), (descricao.SUBSCRICOES, "LINHAS = (\n"),
            (descricao.SUBSCRICOES, 'LINHAS = (("outbound", "a.b", 1, "transacao", False),)\n'),
            (cli.TABELA, "version: 1\n"),
        ):
            with self.subTest(relativo=relativo, texto=texto):
                self.setUp()
                if texto is None:
                    (self.raiz / relativo).unlink()
                else:
                    self.escrever(relativo, texto)
                codigo, saida = self.correr("check")
                self.assertEqual(codigo, 2, saida)
                self.assertIn("não se conseguiu ler", saida)
                self.assertEqual(self.correr("check", "--aviso")[0], 0)


class TestTabela(Caso):
    def test_diz_de_cada_nome_se_producao_o_tem(self):
        """É a do `infra/paridade.yaml`: a razão e o credor saem de lá."""
        mais = "  pay:\n    image: y\n    environment:\n      PAY_PORT: \"1\"\n"
        self.escrever(descricao.STAGING, COMPOSE.format(ambiente="staging", mais=mais))
        _, saida = self.correr("tabela")
        for linha in (
            "| servico | `gwy` | igual | | |",
            "| servico | `pay` | **só em staging, por explicar** | | |",
            "| variavel | `pay:PAY_PORT` | não: falta o serviço `pay` | | |",
            "| job | `purga` | em_falta: só em staging | Produção não tem agendador. | KAM-428 |",
            "| job | `parado` | não corre em nenhum dos dois | Falta o processo (KAM-079). | KAM-079 |",
        ):
            self.assertIn(linha, saida)


if __name__ == "__main__":
    unittest.main()
