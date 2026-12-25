"""Os gates 4 e 8 em jobs paralelos (KAM-418), sem tirar ensaio nenhum.

O fundador aprovou a divisao a 2026-12-22 porque mantem os mesmos ensaios e o
mesmo criterio. Estes ensaios sao o que torna isso verificavel: uma suite que
fique fora de todos os grupos, uma parte que a *matrix* do `ci.yaml` deixe de
correr, ou um limiar conferido sobre uma parte em vez do total, ficavam verdes
em silencio — o gate passava, e corria menos do que dizia.

Le-se o `Makefile` e o `ci.yaml` como texto, na forma dos outros ensaios do
`lint_arch` sobre o *workflow* (`test_ci_gate2.py`, `test_ci_preparar.py`).
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MAKEFILE = ROOT / "Makefile"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yaml"
RULESET = ROOT / ".github" / "rulesets" / "main.json"

#: As suites que o gate 8 corria na corrida 50923652340, antes da divisao.
#: Nenhuma pode desaparecer; uma nova entra no `ci-8` com o seu grupo e nao
#: precisa de vir aqui (a uniao com o `gate_bd.SUITES` e do
#: `db/tests/test_mutacoes.py`).
SUITES_DO_GATE_8_NO_KAM_418 = frozenset({
    "tests", "tests_identidade", "tests_eventos", "tests_eventos_consumo",
    "tests_eventos_carga", "tests_auditoria_carga", "tests_ten", "tests_entrada",
    "tests_entrada_carga", "tests_chr", "tests_outbound", "tests_handoff",
    "tests_media", "tests_modos", "tests_avisos", "tests_agr", "tests_servicos",
    "tests_produtos", "tests_pagamentos", "tests_encomendas", "tests_lote",
})


def _variavel(texto: str, nome: str) -> str:
    achado = re.search(rf"(?m)^{nome} :?= (.*)$", texto)
    assert achado, f"variavel `{nome}` nao encontrada no Makefile"
    return achado.group(1).strip()


def _receita(texto: str, alvo: str) -> list[str]:
    """As linhas de receita de um alvo, sem comentarios `@#`."""
    achado = re.search(rf"(?m)^{re.escape(alvo)}:[^\n]*\n((?:\t[^\n]*\n|\n(?=\t))*)", texto)
    assert achado, f"alvo `{alvo}` sem receita"
    return [l for l in achado.group(1).splitlines()
            if l.startswith("\t") and not l.lstrip("\t").startswith("@#")]


def _job(texto: str, chave: str) -> str:
    """O corpo de um job do `ci.yaml`, ate ao job seguinte."""
    achado = re.search(rf"(?m)^  {re.escape(chave)}:\n((?:    .*\n|\n)*)", texto)
    assert achado, f"job `{chave}` nao encontrado no ci.yaml"
    return achado.group(1)


def _matrix(job: str, eixo: str) -> list[str]:
    achado = re.search(rf"(?m)^        {eixo}: \[([^\]]*)\]\s*$", job)
    assert achado, f"eixo `{eixo}` da matrix nao encontrado"
    return [v.strip() for v in achado.group(1).split(",") if v.strip()]


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.makefile = MAKEFILE.read_text(encoding="utf-8")
        self.workflow = WORKFLOW.read_text(encoding="utf-8")


class TestGate8EmGrupos(_Base):
    def grupos(self) -> list[str]:
        return _variavel(self.makefile, "GRUPOS8").split()

    def suites_por_grupo(self) -> dict[str, list[str]]:
        por_grupo: dict[str, list[str]] = {}
        for linha in _receita(self.makefile, "ci-8"):
            if "--suite" not in linha and "gate_bd.py" not in linha:
                continue
            achado = re.fullmatch(r"\t@\$\(SUITE8\) ([a-z]+) --suite (\w+)", linha)
            self.assertIsNotNone(
                achado,
                f"linha de suite do `ci-8` fora do `$(SUITE8) <grupo> --suite <nome>`: "
                f"{linha!r}. Uma suite sem grupo nao correria em job nenhum do CI.",
            )
            por_grupo.setdefault(achado.group(1), []).append(achado.group(2))
        return por_grupo

    def test_cada_suite_declara_um_grupo_conhecido(self) -> None:
        por_grupo = self.suites_por_grupo()
        self.assertEqual(set(por_grupo) - set(self.grupos()), set())

    def test_nenhum_grupo_esta_vazio(self) -> None:
        """Um job da matrix sem suites seria verde sem provar nada."""
        por_grupo = self.suites_por_grupo()
        for grupo in self.grupos():
            with self.subTest(grupo=grupo):
                self.assertTrue(por_grupo.get(grupo), f"grupo `{grupo}` sem suites")

    def test_nenhuma_suite_desapareceu_nem_corre_duas_vezes(self) -> None:
        todas = [s for suites in self.suites_por_grupo().values() for s in suites]
        self.assertEqual(len(todas), len(set(todas)), "uma suite em dois grupos")
        self.assertEqual(SUITES_DO_GATE_8_NO_KAM_418 - set(todas), set(),
                         "suites que o gate 8 corria antes do KAM-418 e ja nao corre")

    def test_a_carga_de_eventos_corre_sozinha(self) -> None:
        self.assertEqual(self.suites_por_grupo()["carga"], ["tests_eventos_carga"])

    def test_a_matrix_do_ci_e_a_lista_de_grupos(self) -> None:
        job = _job(self.workflow, "gate-8-migracoes")
        self.assertEqual(_matrix(job, "grupo"), self.grupos())
        self.assertIn("run: make ci-8 GRUPO8=${{ matrix.grupo }}\n", job)
        self.assertIn("fail-fast: false", job)

    def test_o_envoltorio_recusa_grupo_desconhecido_e_nao_engole_o_codigo(self) -> None:
        envoltorio = _variavel(self.makefile, "SUITE8")
        self.assertIn('exit 2', envoltorio)
        self.assertIn('exec "$$0" db/gate_bd.py "$$@"', envoltorio)
        self.assertTrue(envoltorio.endswith('"$(VENV_PYTHON)"'))
        receita = "\n".join(_receita(self.makefile, "ci-8"))
        self.assertIn('nao e um de: $(GRUPOS8)', receita)

    def test_as_mutacoes_aplicaveis_correm_num_grupo(self) -> None:
        receita = "\n".join(_receita(self.makefile, "ci-8"))
        self.assertIn('[ -z "$(GRUPO8)" ] || [ "$(GRUPO8)" = migracoes ]', receita)
        self.assertIn("$(PYTHON) db/mutacoes.py --aplicaveis", receita)
        self.assertIn("migracoes", self.grupos())


class TestGate4EmPartes(_Base):
    def partes(self) -> list[str]:
        return _variavel(self.makefile, "PARTES4").split()

    def test_a_matrix_do_ci_e_a_lista_de_partes(self) -> None:
        job = _job(self.workflow, "gate-4-partes")
        self.assertEqual(_matrix(job, "parte"), self.partes())
        self.assertIn("run: make ci-4-${{ matrix.parte }}\n", job)
        self.assertIn("name: cobertura-${{ matrix.parte }}", job)
        for parte in self.partes():
            with self.subTest(parte=parte):
                _receita(self.makefile, f"ci-4-{parte}")

    def test_as_partes_correm_tudo_o_que_o_ci_4_corre(self) -> None:
        """Os mesmos passos do `ci-4`, e a uniao das suites de `tools/` inteira."""
        partes = {p: "\n".join(_receita(self.makefile, f"ci-4-{p}")) for p in self.partes()}
        juntas = "\n".join(partes.values())
        self.assertRegex(self.makefile, r"(?m)^ci-4-curtas: coverage-node$")
        for passo in ("$(MAKE) suites-da-fabrica", "$(MAKE) ordem-dos-ensaios",
                      "$(MAKE) coverage-python PARTE_PY=libs-agr\n"):
            with self.subTest(passo=passo):
                self.assertIn(passo, juntas + "\n")
        grupos = re.findall(r'coverage-python PARTE_PY=tools SUITES_DE_TOOLS="\$\((\w+)\)"', juntas)
        self.assertEqual(sorted(grupos), ["SUITES_CURTAS", "SUITES_LONGAS", "SUITES_SOZINHAS"])
        # As curtas sao o complemento das outras duas: a uniao e a descoberta.
        self.assertEqual(
            _variavel(self.makefile, "SUITES_CURTAS"),
            "$(filter-out $(SUITES_SOZINHAS) $(SUITES_LONGAS),$(SUITES_DE_TOOLS))",
        )

    def test_as_longas_e_as_sozinhas_nao_se_sobrepoem(self) -> None:
        """Uma suite nas duas listas correria em dois jobs."""
        longas = set(_variavel(self.makefile, "SUITES_LONGAS").split())
        sozinhas = set(_variavel(self.makefile, "SUITES_SOZINHAS").split())
        self.assertEqual(longas & sozinhas, set())

    def test_o_parte_py_desconhecido_e_erro(self) -> None:
        """Um erro de escrita no `PARTE_PY` nao pode correr tudo calado."""
        receita = "\n".join(_receita(self.makefile, "coverage-python"))
        self.assertIn('case "$(PARTE_PY)" in ""|tools|libs-agr) ;;', receita)

    def test_as_suites_longas_existem_no_disco(self) -> None:
        for suite in _variavel(self.makefile, "SUITES_LONGAS").split():
            with self.subTest(suite=suite):
                self.assertTrue(list((ROOT / "tools" / suite / "tests").glob("test_*.py")))

    def test_a_parte_tools_nao_corre_o_libs_agr_e_vice_versa(self) -> None:
        """Cada linha de comando (`@`) do `coverage-python` e de uma parte so."""
        da_parte_libs = ("libs/py-core", "services/agr", "python-libs", "python-agr",
                         "python-services-agr")
        comandos = [l for l in _receita(self.makefile, "coverage-python") if l.startswith("\t@")]
        self.assertTrue(comandos)
        for linha in comandos:
            if linha.startswith('\t@echo "') or linha == "\t@mkdir -p ci/coverage" \
                    or linha.startswith('\t@case "$(PARTE_PY)" in'):
                continue
            with self.subTest(linha=linha[:70]):
                # `[ ... ] || a && b` le-se `([ ... ] || a) && b`: o `b` corria na
                # parte que devia saltar a linha.
                if linha.startswith("\t@$(SALTA_SE_"):
                    self.assertNotIn("&&", linha)
                    self.assertNotIn(";", linha)
                if any(marca in linha for marca in da_parte_libs):
                    self.assertTrue(linha.startswith("\t@$(SALTA_SE_TOOLS) "), linha)
                else:
                    self.assertTrue(
                        linha.startswith("\t@$(SALTA_SE_LIBS) ")
                        or linha.startswith("\t@if [ ! -x ")
                        or linha.startswith('\t@if [ "$(PARTE_PY)" = libs-agr ]; then exit 0; fi; '),
                        linha)

    def test_o_limiar_confere_a_uniao_e_mede_o_total(self) -> None:
        receita = "\n".join(_receita(self.makefile, "ci-4-limiar"))
        uniao = receita.index("for suite in $(SUITES_DE_TOOLS); do")
        combine = receita.index("coverage combine --quiet $(ROOT)/ci/coverage/dados-tools-*.cov")
        lcov = receita.index("-o $(ROOT)/ci/coverage/python-tools.lcov")
        limiar = receita.index("tools/coverage_gate.py --root $(ROOT)")
        self.assertLess(uniao, combine)
        self.assertLess(combine, lcov)
        self.assertLess(lcov, limiar)
        self.assertIn("ci/coverage/suites-*.txt", receita)
        self.assertIn("$(foreach p,$(PACOTES_NODE),", receita)

    def test_o_lcov_parcial_nao_chega_ao_limiar(self) -> None:
        """So o LCOV do total pode chegar ao `coverage_gate`."""
        arruma = _variavel(self.makefile, "ARRUMA_PARTE4")
        self.assertIn("rm -f ci/coverage/python-tools.lcov", arruma)
        self.assertIn("mv tools/.coverage ci/coverage/dados-tools-$(1).cov", arruma)

    def test_o_job_final_guarda_o_contexto_exigido(self) -> None:
        exigidos = {c["context"] for regra in json.loads(RULESET.read_text(encoding="utf-8"))["rules"]
                    if regra["type"] == "required_status_checks"
                    for c in regra["parameters"]["required_status_checks"]}
        self.assertIn("gate 4 — unit e cobertura", exigidos)
        self.assertEqual(self.workflow.count('name: "gate 4 — unit e cobertura"'), 1)
        job = _job(self.workflow, "gate-4-unit")
        self.assertIn('name: "gate 4 — unit e cobertura"', job)
        # Ao nivel do job, e nao de um passo: o passo do arquivo tambem tem
        # `if: always()`, e um `assertIn` no corpo passava sem a condicao do job
        # (achado da revisao adversarial do KAM-418).
        self.assertIn("\n    needs: gate-4-partes\n    if: always()\n", "\n" + job)
        self.assertIn("resultado='${{ needs.gate-4-partes.result }}'", job)
        self.assertIn('if [ "$resultado" != "success" ]; then', job)
        self.assertIn("pattern: cobertura-*", job)
        self.assertIn("run: make ci-4-limiar\n", job)

    def test_o_make_ci_4_local_continua_inteiro(self) -> None:
        receita = "\n".join(_receita(self.makefile, "ci-4"))
        self.assertNotIn("PARTE_PY", receita)
        self.assertIn("$(MAKE) coverage-python ||", receita)
        self.assertRegex(self.makefile, r"(?m)^ci-4: coverage-node$")


class TestG1EmPartes(_Base):
    """KAM-473: as partes do G1. Que juntas corram tudo, prova-o o `test_medicoes.py`."""

    def test_a_matrix_do_ci_e_a_lista_de_partes(self) -> None:
        job = _job(self.workflow, "gate-g1-jornadas")
        self.assertEqual(_matrix(job, "parte"), _variavel(self.makefile, "PARTES_G1").split())
        self.assertIn("run: make ci-g1 PARTE_G1=${{ matrix.parte }}\n", job)
        self.assertIn("fail-fast: false", job)
        self.assertIn("\n    continue-on-error: true\n", job)

    def test_o_detalhe_de_uma_falha_sai_antes_do_fim_da_suite(self) -> None:
        """Um `gate_bd` que corta a suite por tempo leva a lista do fim."""
        especificacao = importlib.util.spec_from_file_location("correr_suite", ROOT / "db" / "correr_suite.py")
        modulo = importlib.util.module_from_spec(especificacao)
        especificacao.loader.exec_module(modulo)
        saida = io.StringIO()
        visto: dict[str, str] = {}

        class Ensaio(unittest.TestCase):
            def test_1_falha(self) -> None:
                self.fail("razao da falha")

            def test_2_erro(self) -> None:
                raise RuntimeError("razao do erro")

            def test_3_parcial(self) -> None:
                with self.subTest(passo=1):
                    self.fail("razao do passo")

            def test_4_a_seguir(self) -> None:
                visto["ate aqui"] = saida.getvalue()

        unittest.TextTestRunner(saida, verbosity=2, resultclass=modulo.DetalheNaHora).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Ensaio))
        for razao in ("razao da falha", "razao do erro", "razao do passo"):
            with self.subTest(razao=razao):
                self.assertIn(razao, visto["ate aqui"])
        self.assertNotIn("FAIL:", visto["ate aqui"])


class TestAgregador(_Base):
    def test_o_agregador_espera_pelos_jobs_novos(self) -> None:
        job = _job(self.workflow, "gates-em-ambito")
        needs = re.search(r"(?m)^    needs:\n((?:      - .*\n)+)", job).group(1)
        nomes = re.findall(r"- ([\w-]+)", needs)
        for chave in ("gate-4-partes", "gate-4-unit", "gate-8-migracoes"):
            with self.subTest(chave=chave):
                self.assertIn(chave, nomes)
        self.assertIn(f"esperados={len(nomes)}\n", job)


if __name__ == "__main__":
    unittest.main()
