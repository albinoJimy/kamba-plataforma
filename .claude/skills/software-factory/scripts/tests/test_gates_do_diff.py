"""O roteamento dos diffs simulados, contra os dados reais do `roteamento.json`.

Os quatro diffs do criterio 4 do KAM-315 (so `specs/`, um `tools/<x>/`, um
`db/migrations/` e um misto), cada um com o que tem de pedir **e** com o que nao pode
pedir: um diff de documentacao que mandasse correr o gate 8 seria o «de mais» que o
ticket quer acabar. E os comandos comparados com as receitas do `Makefile`, para que
os dados nao percam um passo do alvo sem ninguem dar por isso.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fonte  # noqa: E402
import gates_do_diff as gdd  # noqa: E402

RAIZ = Path(__file__).resolve().parents[5]
DADOS = gdd.carregar()
MAKEFILE = (RAIZ / "Makefile").read_text(encoding="utf-8")


def m(caminho: str, *linhas: str, estado: str = "M", removidas: tuple[str, ...] = (),
      texto: str = "") -> gdd.Mudanca:
    return gdd.Mudanca(estado, caminho, list(linhas), list(removidas), texto)


def plano(*mudancas: gdd.Mudanca) -> gdd.Plano:
    return gdd.rotear(DADOS, list(mudancas))


def regras(p: gdd.Plano) -> list[str]:
    return [regra["regra"] for regra, _ in p.transversais]


class TestQuatroDiffs(unittest.TestCase):
    def test_so_specs_pede_os_linters_de_prosa_e_nada_caro(self) -> None:
        p = plano(m("specs/tickets/exemplo.md", "texto"))
        self.assertEqual(list(p.gates), ["ci-3", "ci-3c", "mutacoes-aplicaveis", "ci-9"])
        self.assertEqual(regras(p), [])

    def test_specs_com_tabela_de_estado_nova_poe_o_lint_bloco(self) -> None:
        p = plano(m("specs/tickets/exemplo.md", "| Critério | Estado | Evidência |"))
        self.assertIn("ci-4", p.gates)
        self.assertEqual(regras(p), ["Uma secção de verificação nova sobe o piso do lint_bloco"])
        saida = gdd.imprimir(DADOS, p, MAKEFILE, RAIZ)
        self.assertIn("unittest discover -s tools/lint_bloco/tests -t tools", saida)
        self.assertLess(saida.index("Regras transversais"), saida.index("ci-3 —"))

    def test_tools_pede_o_2_e_o_4_e_a_suite_da_ferramenta(self) -> None:
        p = plano(m("tools/lint_refs/lint.py", "x = 1"))
        self.assertEqual(list(p.gates), ["mutacoes-aplicaveis", "ci-2", "ci-9", "ci-4"])
        self.assertIn("O 4 corre as suites de tools/, e não basta o CLI a zero", regras(p))
        saida = gdd.imprimir(DADOS, p, MAKEFILE, RAIZ)
        self.assertIn("$ .venv/Scripts/python.exe -m unittest discover -s tools/lint_refs/tests -t tools",
                      saida)
        self.assertIn("$ python db/mutacoes.py --aplicaveis", saida)
        self.assertNotIn("ci-8", p.gates)

    def test_migracao_nova_com_tabela_e_tenant(self) -> None:
        p = plano(m("db/migrations/versions/0099_x.py", 'revision = "0099"',
                    "    op.create_table('coisas', sa.Column('tenant_id'))", estado="A"))
        for gate in ("ci-3b", "ci-6", "x11", "ci-8", "mutacoes-aplicaveis", "ci-9"):
            self.assertIn(gate, p.gates)
        self.assertEqual(regras(p), ["Uma tabela nova põe as listas fechadas do 8",
                                     "Uma migração não fundida de cada vez"])
        self.assertNotIn("ci-3", p.gates)
        saida = gdd.imprimir(DADOS, p, MAKEFILE, RAIZ)
        self.assertEqual(saida.count("db/gate_bd.py --suite "),
                         len(gdd.suites_do_alvo(MAKEFILE, "ci-8")) + 1)  # + o tests_isolamento

    def test_migracao_alterada_sem_tabela_nem_tenant_nao_pede_o_6(self) -> None:
        p = plano(m("db/migrations/versions/0042_x.py", "    op.add_column('a', 'b')"))
        self.assertIn("ci-8", p.gates)
        self.assertNotIn("ci-6", p.gates)
        self.assertEqual(regras(p), [])

    def test_migracao_que_apaga_uma_politica_pede_o_6(self) -> None:
        p = plano(m("db/migrations/versions/0042_x.py", removidas=("CREATE POLICY p ON t",)))
        self.assertIn("ci-6", p.gates)

    def test_misto_junta_os_eixos_pela_ordem_fail_fast(self) -> None:
        p = plano(m("specs/02_Dicionario_de_Dados_Canonico.md", "| 1.99 | emenda |"),
                  m("registry/idx.yaml", "subscriptions: []"),
                  m("services/com/src/x.ts", "# TYPE kamba_x counter", estado="A"),
                  m("services/agr/egress.yaml", "destinos:"),
                  m("infra/compose/docker-compose.prod.yml", "FOO: ${FOO:?}"))
        self.assertEqual(list(p.gates)[:4], ["ci-3", "ci-3b", "ci-3c", "ci-waivers"])
        ordem = {g: DADOS["gates"][g]["ordem"] for g in p.gates}
        self.assertLess(ordem["ci-3"], ordem["ci-2"])
        self.assertLess(ordem["ci-2"], ordem["ci-4"])
        self.assertLess(ordem["ci-4"], ordem["ci-8"] if "ci-8" in ordem else 99)
        self.assertLess(ordem["ci-4"], ordem["ci-6"])
        for gate in ("ci-2", "ci-4", "ci-6", "ci-7", "ci-7-meta", "ci-11", "x11", "smoke"):
            self.assertIn(gate, p.gates)
        self.assertEqual(set(regras(p)), {
            "O 3b corre três comandos, não só o canon_lint",
            "Um módulo novo de métricas põe o obs_lint",
            "O contract_diff fixa as subscrições do registry",
            "Um destino de egress no AGR toca no canário do 11",
            "Uma variável obrigatória nova no compose de produção toca no egress_dez",
        })


class TestEixos(unittest.TestCase):
    def test_os_schemas_de_evento_pedem_o_3b_e_o_7(self) -> None:
        p = plano(m("contratos/eventos/com/x.schema.json", "{}"))
        self.assertIn("ci-3b", p.gates)
        self.assertIn("ci-7", p.gates)

    def test_o_7_traz_o_meta_o_6_traz_o_x11_e_o_11_os_waivers(self) -> None:
        self.assertIn("ci-7-meta", plano(m("registry/idx.yaml", "x")).gates)
        self.assertIn("x11", plano(m("db/rls.py", "x")).gates)
        self.assertIn("ci-waivers", plano(m("pnpm-lock.yaml", "x")).gates)

    def test_o_auxiliar_da_rls_pede_o_6_sem_palavra_chave(self) -> None:
        self.assertIn("ci-6", plano(m("db/rls.py", "x = 1")).gates)

    def test_mermaid_le_o_ficheiro_e_nao_so_a_cerca(self) -> None:
        corpo = m("docs/x.md", "  A --> B", texto="```mermaid\ngraph TD\n  A --> B\n```\n")
        self.assertIn("mermaid", plano(corpo).gates)
        self.assertNotIn("mermaid", plano(m("docs/x.md", "texto", texto="texto\n")).gates)

    def test_servico_typescript_pede_o_smoke(self) -> None:
        self.assertIn("smoke", plano(m("services/gwy/src/app.ts", "x")).gates)


class TestRegras(unittest.TestCase):
    def test_sao_as_treze_cada_uma_com_licao(self) -> None:
        # As doze do criterio 3 do KAM-315, e a estacao «jornada do cliente» do KAM-347.
        self.assertEqual(len(DADOS["transversais"]), 13)
        for regra in DADOS["transversais"]:
            self.assertTrue(regra["licao"].strip(), regra["regra"])

    def test_a_estacao_jornada_tem_as_superficies_do_g3(self) -> None:
        """KAM-347: o gatilho da estacao e o `lint_backlog.staging` (G3) leem a mesma lista."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "tools"))
        from lint_backlog.staging import SUPERFICIES

        (regra,) = [r for r in DADOS["transversais"] if "jornada do cliente" in r["regra"]]
        self.assertEqual(regra["caminhos"], [s + "*" if s.endswith("/") else s for s in SUPERFICIES])
        nomes = [r["regra"] for r, _ in plano(m("packages/core-ts/src/hnd/estados.ts", "x")).transversais]
        self.assertIn(regra["regra"], nomes)
        self.assertNotIn(regra["regra"], [r["regra"] for r, _ in plano(m("services/gwy/src/app.ts", "x")).transversais])

    def test_um_gate_citado_que_nao_existe_e_recusado(self) -> None:
        partido = {**DADOS, "eixos": [{"tocaste": "x", "caminhos": ["*"], "gates": ["ci-99"]}]}
        with self.assertRaises(gdd.DadosIncoerentes):
            gdd.validar(partido)

    def test_um_inclui_que_nao_existe_e_recusado(self) -> None:
        gates = {**DADOS["gates"], "ci-7": {**DADOS["gates"]["ci-7"], "inclui": ["ci-77"]}}
        with self.assertRaises(gdd.DadosIncoerentes):
            gdd.validar({**DADOS, "gates": gates})

    def test_regra_sem_licao_e_recusada(self) -> None:
        sem = [{**DADOS["transversais"][0], "licao": ""}]
        with self.assertRaises(gdd.DadosIncoerentes):
            gdd.validar({**DADOS, "transversais": sem})

    def test_metricas_pela_marca_de_exposicao_e_nao_pelo_nome(self) -> None:
        regra = "Um módulo novo de métricas põe o obs_lint"
        self.assertIn(regra, regras(plano(m("packages/core-ts/src/eventos/metricas_ponte.ts",
                                              "  '# TYPE x gauge',"))))
        self.assertNotIn(regra, regras(plano(m("services/com/src/metricas.ts", "x"))))
        self.assertNotIn(regra, regras(plano(m("services/com/tests/x.test.ts", "# TYPE x"))))

    def test_o_inventario_usa_os_padroes_do_varredor(self) -> None:
        regra = "O inventário de números do 7 varre a árvore toda"
        self.assertIn(regra, regras(plano(m("docs/x.md", "liga para +244 923456789"))))
        self.assertIn(regra, regras(plano(m("docs/x.md", removidas=("+244923456789",)))))
        self.assertNotIn(regra, regras(plano(m("docs/x.md", "o indicativo +244 e mais nada"))))
        self.assertNotIn(regra, regras(plano(m("x.test.ts", 'const n = "+999123456789"'))))
        self.assertNotIn(regra, regras(plano(m(".claude/x.py", "+244923456789"))))

    def test_rota_nova_dentro_de_uma_app_que_ja_existe(self) -> None:
        regra = "Uma rota nova pede bateria e condutor"
        self.assertIn(regra, regras(plano(m("services/com/src/app.ts", "  app.get('/metrics', h)"))))
        self.assertIn(regra, regras(plano(m("services/com/src/app.ts", "export function criarApp()"))))
        self.assertNotIn(regra, regras(plano(m("services/com/src/app.ts", "const x = 1"))))

    def test_cada_comando_docker_e_marcado(self) -> None:
        for nome, gate in DADOS["gates"].items():
            for comando in gate["comandos"]:
                if re.search(r"docker |gate_bd\.py|egress-dez|inspeccao", comando["cmd"]):
                    self.assertTrue(comando.get("contentor"), f"{nome}: {comando['cmd'][:60]}")


def receita(alvo: str, vistos: set[str] | None = None) -> str:
    """A receita de um alvo do `Makefile`, com os `$(MAKE) x` e os pre-requisitos."""
    vistos = vistos if vistos is not None else set()
    if alvo in vistos:
        return ""
    vistos.add(alvo)
    achado = re.search(rf"^{re.escape(alvo)}:([^\n]*)\n(.*?)(?=^[A-Za-z0-9_.-]+:|\Z)",
                       MAKEFILE, re.MULTILINE | re.DOTALL)
    if achado is None:
        return ""
    corpo = "\n".join(l for l in achado.group(2).splitlines()
                      if l.startswith("\t") and not l.strip().startswith("@#"))
    filhos = re.findall(r"\$\(MAKE\) ([\w-]+)", corpo) + achado.group(1).split()
    return corpo + "".join(receita(f, vistos) for f in filhos)


def comandos_do_gate(nome: str) -> str:
    gate = DADOS["gates"][nome]
    texto = " ".join(c["cmd"] for c in gate["comandos"])
    return texto + " ".join(comandos_do_gate(i) for i in gate.get("inclui", []))


class TestComandosContraOMakefile(unittest.TestCase):
    #: O que nao se pede aos dados: a cobertura e o seu gate correm no CI (nota do 4),
    #: o `sbom` corre aqui por `-m sbom` e o `release`, `ruleset_check` sao doutros alvos.
    FORA = {"coverage_gate", "healthz_check", "doctor", "coverage"}

    def test_cada_modulo_python_da_receita_esta_nos_comandos(self) -> None:
        for nome in DADOS["gates"]:
            corpo = receita(nome)
            if not corpo:
                continue
            modulos = set(re.findall(r"from (\w+)\.cli import|-m (\w+)|(?:tools|db)/(\w+)\.py", corpo))
            modulos = {x for trio in modulos for x in trio if x} - self.FORA
            dados = comandos_do_gate(nome)
            for modulo in modulos:
                self.assertIn(modulo, dados, f"{nome}: o Makefile corre {modulo}")

    def test_cada_subcomando_dos_linters_esta_nos_comandos(self) -> None:
        for nome in ("ci-2", "ci-3", "ci-3b", "ci-9", "ci-11", "x11", "ci-6"):
            corpo = receita(nome)
            for modulo, sub in re.findall(r"-m (\w+) --root \$\(ROOT\) ([\w-]+)", corpo):
                self.assertRegex(comandos_do_gate(nome), rf"{modulo} --root \S+ {sub}",
                                 f"{nome}: {modulo} {sub}")

    def test_as_suites_do_8_vem_do_makefile(self) -> None:
        suites = gdd.suites_do_alvo(MAKEFILE, "ci-8")
        self.assertIn("tests", suites)
        self.assertNotIn("tests_isolamento", suites)  # e do 6, no alvo de cima
        linhas = gdd.expandir(DADOS["gates"]["ci-8"]["comandos"][0], [], MAKEFILE)
        self.assertEqual(len(linhas), len(suites))

    def test_alvo_sem_suites_e_erro_e_nao_lista_vazia(self) -> None:
        with self.assertRaises(gdd.DadosIncoerentes):
            gdd.suites_do_alvo("ci-8:\n\t@echo nada\n\nci-9:\n\t@x --suite y\n", "ci-8")

    def test_o_alvo_acaba_no_alvo_seguinte(self) -> None:
        texto = "ci-8:\n\t@a --suite um\n## ci-9: x\nci-9:\n\t@b --suite dois\n"
        self.assertEqual(gdd.suites_do_alvo(texto, "ci-8"), ["um"])

    def test_ferramenta_sem_suite_python_nao_imprime_comando(self) -> None:
        comando = {"cmd": "discover -s tools/{ferramenta}/tests"}
        casadas = [m("tools/requirements/tools.txt"), m("tools/coverage_gate.py"),
                   m("tools/meta-sim/src/cli.ts"), m("tools/lint_refs/lint.py")]
        self.assertEqual(gdd.expandir(comando, casadas, "", RAIZ),
                         ["discover -s tools/lint_refs/tests"])


class TestPatch(unittest.TestCase):
    def test_linha_que_comeca_por_mais_mais_nao_muda_de_ficheiro(self) -> None:
        patch = ("diff --git a/x.md b/x.md\nindex 1..2 100644\n--- a/x.md\n+++ b/x.md\n"
                 "@@ -1,0 +2,2 @@\n+++ nao e cabecalho\n+segunda\n"
                 "diff --git a/y.md b/y.md\nnew file mode 100644\n--- /dev/null\n+++ b/y.md\n"
                 "@@ -0,0 +1 @@\n+nova\n")
        mais, menos = gdd.linhas_do_patch(patch)
        self.assertEqual(mais, {"x.md": ["++ nao e cabecalho", "segunda"], "y.md": ["nova"]})
        self.assertEqual(menos, {})

    def test_hunk_que_remove_menos_menos_e_acrescenta_mais_mais(self) -> None:
        patch = ("diff --git a/x.md b/x.md\nindex 1..2 100644\n--- a/x.md\n+++ b/x.md\n"
                 "@@ -3 +3 @@\n--- velha\n+++ nova\n")
        mais, menos = gdd.linhas_do_patch(patch)
        self.assertEqual((mais, menos), ({"x.md": ["++ nova"]}, {"x.md": ["-- velha"]}))

    def test_ficheiro_apagado_da_as_removidas(self) -> None:
        patch = "diff --git a/z.md b/z.md\ndeleted file mode 100644\n--- a/z.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-velha\n"
        self.assertEqual(gdd.linhas_do_patch(patch), ({}, {"z.md": ["velha"]}))


class TestDiffNumRepositorio(unittest.TestCase):
    """O `ler_diff` e o `main` num repositorio descartavel: base, ramo, por versionar."""

    def setUp(self) -> None:
        self.pasta = tempfile.TemporaryDirectory()
        self.antes = os.getcwd()
        os.chdir(self.pasta.name)
        self.addCleanup(self._limpar)
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
        corre = lambda *a: subprocess.run([*git, *a], check=True, capture_output=True)  # noqa: E731
        corre("init", "-q", "-b", "main")
        Path("specs").mkdir()
        Path("specs/a.md").write_text("um\n", encoding="utf-8")
        corre("add", ".")
        corre("commit", "-q", "-m", "base")
        corre("update-ref", "refs/remotes/publico/main", "HEAD")
        Path("specs/a.md").write_text("um\n+244 923456789\n", encoding="utf-8")
        Path("tools").mkdir()
        Path("tools/novo.py").write_text("x = 1\n", encoding="utf-8")

    def _limpar(self) -> None:
        os.chdir(self.antes)
        fonte._RAIZES.clear()
        self.pasta.cleanup()

    def test_le_o_alterado_com_as_linhas_e_o_por_versionar(self) -> None:
        _, mudancas = gdd.ler_diff("refs/remotes/publico/main")
        por = {mu.caminho: mu for mu in mudancas}
        self.assertEqual(por["specs/a.md"].estado, "M")
        self.assertEqual(por["specs/a.md"].linhas, ["+244 923456789"])
        self.assertEqual(por["tools/novo.py"].estado, "A")
        self.assertEqual(por["tools/novo.py"].linhas, ["x = 1"])

    def test_base_que_nao_existe_sai_com_2(self) -> None:
        with open(os.devnull, "w") as nulo:
            erro, sys.stderr = sys.stderr, nulo
            try:
                self.assertEqual(gdd.main(["--base", "refs/nao/existe"]), 2)
            finally:
                sys.stderr = erro


class TestFonteUnica(unittest.TestCase):
    def test_a_referencia_remete_para_os_dados_e_nao_tem_a_tabela(self) -> None:
        texto = (RAIZ / ".claude/skills/software-factory/references/portoes-e-velocidade.md"
                 ).read_text(encoding="utf-8")
        self.assertIn("scripts/roteamento.json", texto)
        self.assertNotIn("| Tocaste em… | Portões |", texto)


if __name__ == "__main__":
    unittest.main()
