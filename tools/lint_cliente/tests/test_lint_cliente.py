"""KAM-352 (E4): as quatro verificacoes do fluxo do cliente, os canarios e a linha de comandos.

**Nenhum ensaio exige zero achados na arvore real**: as verificacoes estao em aviso, e
um ensaio assim no gate 4 torna-las-ia bloqueantes sem a decisao do fundador. Da arvore
real so se exige que se leia.
"""

from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

from kamba_yaml import load

from lint_cliente import cli, fontes, ids, palavras, recusas, textos

ROOT = Path(__file__).resolve().parents[3]


def _correr(*args: str) -> tuple[int, str]:
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        codigo = cli.main(list(args))
    return codigo, saida.getvalue()


class TestFontes(unittest.TestCase):
    def test_le_as_formas_de_texto_do_ts(self) -> None:
        ts = (
            'export const A = "um" + \'dois\';\n'
            "const B: string =\n  `tres`;\n"
            'export const C = ["a", "", "b"].join("\\n");\n'
            "const D = { x: \"X\", 'y': `Y` } as const;\n"
            'const E = ["p", "q"] as const;\n'
            "const F = `com ${x}`;\n"
            "const G = outra();\n"
            'const H = "a\\u00e9\\"b" /* nota */ + // fim\n  "c";\n'
        )
        lidas = {n: v for n, (_, v) in fontes.constantes_ts(ts).items()}
        self.assertEqual(lidas["A"], "umdois")
        self.assertEqual(lidas["B"], "tres")
        self.assertEqual(lidas["C"], "a\n\nb")
        self.assertEqual(lidas["D"], {"x": "X", "y": "Y"})
        self.assertEqual(lidas["E"], ["p", "q"])
        self.assertEqual(lidas["H"], 'aé"bc')
        self.assertNotIn("F", lidas)  # montado em tempo de execucao: nao se compara
        self.assertNotIn("G", lidas)

    def test_le_as_constantes_do_python(self) -> None:
        py = 'A: Final = (\n    "um "\n    "dois"\n)\nB = re.compile(r"x+", re.I)\nC = f"{y}"\nD, E = 1, 2\n'
        lidas = {n: v for n, (_, v) in fontes.constantes_py(py).items()}
        self.assertEqual(lidas, {"A": "um dois", "B": "x+"})
        self.assertEqual(fontes.constantes_py("def ("), {})

    def test_os_ensaios_nao_sao_produto(self) -> None:
        for rel in ("services/agr/tests/x.py", "packages/a/src/x.test.ts", "db/tests_x/a.py", "a/dist/x.js", "a/x.d.ts"):
            with self.subTest(rel=rel):
                self.assertTrue(fontes.e_ensaio(rel))
        self.assertFalse(fontes.e_ensaio("services/agr/src/kamba_agr/nos.py"))


class TestIds(unittest.TestCase):
    def test_o_canario_morde_nas_duas_linguagens(self) -> None:
        achados = ids.verificar(ids.CANARIO)
        self.assertEqual(len(achados), ids.CANARIO_ESPERADO)
        self.assertTrue(any("canario.py:4" in a and "x_seq" in a for a in achados))
        self.assertTrue(any("canario.ts:3" in a and "handoffSeq" in a for a in achados))

    def test_semente_imutavel_e_literal_nao_contam(self) -> None:
        # Os dois falsos alarmes do hook (`primeiro_ordinal` e o classificador).
        arvore = {
            "services/a/src/a.py": (
                "import hashlib\n"
                "def primeiro(turn_id):\n"
                '    return hashlib.sha256(f"turn_seq:{turn_id}".encode()).digest()\n'
                "def trace(estado):\n"
                "    cru = f\"{estado.get('thread_id')}:{estado.get('turn_id')}\".encode()\n"
                "    return hashlib.sha256(cru).hexdigest()\n"
            )
        }
        self.assertEqual(ids.verificar(arvore), [])

    def test_segue_o_nome_local_e_o_parametro(self) -> None:
        arvore = {
            "services/a/src/a.py": (
                "import hashlib, uuid\n"
                "def draft_id(thread_id, turn_seq):\n"
                '    return hashlib.sha256(f"{thread_id}:{int(turn_seq)}".encode()).hexdigest()\n'
                "def oferta(estado):\n"
                "    cru = f\"{estado.get('thread_id')}:{int(estado.get('turn_seq') or 0)}\"\n"
                "    return uuid.uuid5(NS, cru)\n"
                "def hid(estado):\n"
                "    return id_estavel('handoff', str(estado.handoff_seq))\n"
            )
        }
        achados = ids.verificar(arvore)
        self.assertEqual([a.split(" ")[0] for a in achados], ["services/a/src/a.py:3", "services/a/src/a.py:6", "services/a/src/a.py:8"])

    def test_comentario_e_ficheiro_ilegivel_nao_contam(self) -> None:
        arvore = {
            "packages/a/src/a.ts": "// createHash de um turnSeq, so prosa\nconst a = 1;\n",
            "services/a/src/b.py": "def (\n",
            "services/a/src/c.txt": "createHash turnSeq\n",
        }
        self.assertEqual(ids.verificar(arvore), [])


class TestTextos(unittest.TestCase):
    REGISTO = """version: 1
textos:
  - id: um
    texto: "Olá. Diga-me o que procura."
    accao_seguinte: "dizer o que procura"
    copias:
      - "services/a/src/a.py#MSG_UM"
      - "services/b/src/b.ts#MSG_UM"
  - id: varias
    linhas:
      - "linha 1"
      - ""
      - "linha 2"
    accao_seguinte: null
    copias:
      - "services/b/src/b.ts#TEXTO_VARIAS"
  - id: parte
    texto: "Valor:"
    parte_de: um
    copias:
      - "services/b/src/b.ts#MSG_SUMIU"
fora_do_registo:
  - copia: "services/b/src/b.ts#TEXTO_CODIGO"
    razao: "um codigo"
"""

    def test_o_canario_morde(self) -> None:
        achados = textos.verificar(load(textos.CANARIO_REGISTO), textos.CANARIO)
        self.assertEqual(len(achados), textos.CANARIO_ESPERADO)
        self.assertIn("texto_divergente", achados[0])
        self.assertIn("worker-canal", achados[0])

    def test_cada_codigo_de_achado(self) -> None:
        arvore = {
            "services/a/src/a.py": 'MSG_UM = "Olá. Diga-me o que procura."\nMSG_SOLTO = "solto"\n',
            "services/b/src/b.ts": (
                'export const MSG_UM = "Olá. Diga-me o que procura.";\n'
                'export const TEXTO_VARIAS = ["linha 1", "", "linha 2"].join("\\n");\n'
                'export const TEXTO_CODIGO = "dsar:x";\n'
                'const OUTRO_NOME = "Olá. Diga-me o que procura.";\n'
            ),
            "services/agr/src/kamba_agr/verticais/dono/c.py": 'MSG_AO_DONO = "fora"\n',
        }
        achados = textos.verificar(textos.ler_registo(ROOT, self.REGISTO), arvore)
        codigos = sorted(a.split(" ")[1].rstrip(":") for a in achados)
        self.assertEqual(
            codigos, ["copia_desaparecida", "copia_por_registar", "texto_fora_do_registo", "texto_sem_saida"]
        )
        self.assertFalse(any("MSG_AO_DONO" in a for a in achados))  # o dono fica fora

    def test_a_divergencia_e_achado(self) -> None:
        arvore = {
            "services/a/src/a.py": 'MSG_UM = "Olá. Diga-me o que procura!"\n',
            "services/b/src/b.ts": 'export const MSG_UM = "Olá. Diga-me o que procura.";\n'
            'export const TEXTO_VARIAS = "linha 1\\n\\nlinha 2";\nexport const MSG_SUMIU = "Valor:";\n',
        }
        achados = textos.verificar(textos.ler_registo(ROOT, self.REGISTO), arvore)
        self.assertEqual([a for a in achados if "texto_divergente" in a], [
            "services/a/src/a.py:1 texto_divergente: `MSG_UM` difere de `um` no registo"
        ])

    def test_o_registo_mal_formado_recusa_se(self) -> None:
        for mau in (
            "version: 1\ntextos:\n  - id: a\n    txto: x\n",
            "version: 1\nlixo: 1\n",
            "version: 1\ntextos:\n  - id: a\n  - id: a\n",
            "version: 1\ntextos:\n  - texto: x\n",
            "version: 1\nfora_do_registo:\n  - copia: a\n    porque: b\n",
            "textos: [a, b]\n",
        ):
            with self.subTest(mau=mau), self.assertRaises(textos.RegistoInvalido):
                textos.ler_registo(ROOT, mau)

    def test_o_registo_real_le_se(self) -> None:
        dados = textos.ler_registo(ROOT)
        self.assertGreater(len(dados["textos"]), 0)


class TestPalavras(unittest.TestCase):
    @staticmethod
    def _limpo() -> dict[str, str]:
        arvore = dict(palavras.CANARIO)
        arvore[palavras.PARAR_TS] = 'export const PALAVRAS_DE_PARAR = ["parar", "stop"] as const;\n'
        return arvore

    def test_sair_no_parar_morde_pelo_sentido_corrente(self) -> None:
        arvore = self._limpo()
        arvore[palavras.PARAR_TS] = 'export const PALAVRAS_DE_PARAR = [\n  "parar",\n  "sair",\n] as const;\n'
        achados = palavras.verificar(arvore)
        self.assertEqual(len(achados), 1)
        self.assertIn("«sair»", achados[0])

    def test_o_canario_morde_o_cancelar_no_parar(self) -> None:
        achados = palavras.verificar(palavras.CANARIO)
        self.assertEqual(len(achados), palavras.CANARIO_ESPERADO)
        self.assertIn("«cancelar»", achados[0])
        self.assertIn("«sair»", achados[1])

    def test_sem_o_cancelar_nao_ha_achado(self) -> None:
        self.assertEqual(palavras.verificar(self._limpo()), [])

    def test_a_regra_de_outra_intencao_apanha_a_palavra(self) -> None:
        arvore = dict(palavras.CANARIO)
        arvore[palavras.PARAR_TS] = 'export const PALAVRAS_DE_PARAR = ["parar", "desisto"] as const;\n'
        achados = palavras.verificar(arvore)
        self.assertEqual(len(achados), 1)
        self.assertIn("a regra de cancelar apanha-a", achados[0])

    def test_titulo_igual_na_mesma_intencao_nao_conta(self) -> None:
        arvore = self._limpo()
        arvore[palavras.SAIDA] = (
            'TITULOS = {"falar_com_humano": "Falar com a loja", "menu:humano": "Falar com a loja"}\n'
            'TITULO_DE_CONFIRMACAO = "Confirmar"\nTITULO_DO_ACEITO = "Aceito"\n'
        )
        self.assertEqual(palavras.verificar(arvore), [])

    def test_fonte_desaparecida_e_achado(self) -> None:
        arvore = self._limpo()
        del arvore[palavras.CONTRATO_TS]
        arvore[palavras.VENDEDOR] = '_CANCELAMENTO = re.compile(r"(")\n_REGRAS_DE_INTENCAO = ()\n'
        del arvore[palavras.ORCAMENTO]
        achados = palavras.verificar(arvore)
        self.assertEqual([a.split(" ")[1] for a in achados], ["fonte_desaparecida:"] * 3)

    def test_normalizar_e_a_do_parar_ts(self) -> None:
        self.assertEqual(palavras.normalizar("  PÁRAR!! "), "parar")
        self.assertEqual(palavras.normalizar("menu:humano"), "menu humano")


class TestRecusas(unittest.TestCase):
    def test_o_canario_morde_nas_duas_linguagens(self) -> None:
        achados = recusas.verificar(recusas.CANARIO)
        self.assertEqual(len(achados), recusas.CANARIO_ESPERADO)
        self.assertTrue(all(":4 recusa_sem_registo: 401" in a for a in achados))

    def test_formas_registadas_e_fora_do_ambito(self) -> None:
        arvore = {
            "services/worker-canal/src/a.ts": (
                "app.onError((erro, c) => {\n"
                '  registo?.excepcao(erro, "tratador_falhou");\n'
                '  return c.json({ error: "internal" }, 500);\n'
                "});\n"
                'if (x) { log.warn({ outcome: "y" }); return c.json({}, 400); }\n'
                "return c.json({ ok: true }, 200);\n"
                '// return c.json({ error: "x" }, 400);\n'
            ),
            "services/onboarding-web/src/b.ts": 'return c.json({ erro: "token" }, 403);\n',
            "services/agr/src/kamba_agr/api_interna.py": (
                "def f():\n"
                '    logger.error("recusa", motivo="x")\n'
                '    raise HTTPException(status_code=400)\n'
            ),
        }
        self.assertEqual(recusas.verificar(arvore), [])

    def test_guarda_numa_linha_e_descarte_e_bloco_anterior(self) -> None:
        arvore = {
            "services/worker-canal/src/a.ts": (
                "app.post('/x', async (c) => {\n"
                "  if (a) {\n"
                '    log.warn({ outcome: "a" });\n'
                "  }\n"
                '  return c.json({ error: "b" }, 503);\n'
                "});\n"
                'app.post("/y", async (c) => { const v = 1;\n'
                '  if (v === null) return c.json({ error: "c" }, 400);\n'
                '  return c.json({ outcome: "descartado" }, 200);\n'
                "});\n"
            ),
            "services/agr/src/kamba_agr/api_interna.py": (
                "def f():\n"
                '    return JSONResponse({"outcome": "descartado"}, status_code=200)\n'
                "def g():\n"
                '    METRICAS.contar("recusados")\n'
                '    return Response(status_code=409)\n'
            ),
        }
        achados = recusas.verificar(arvore)
        self.assertEqual(
            [a.split(" recusa_sem_registo: ")[1] for a in achados],
            ["descarte sem log com o motivo", "409 sem log com o motivo", "503 sem log com o motivo",
             "400 sem log com o motivo", "descarte sem log com o motivo"],
        )

    def test_estado_calculado_posicional_e_em_varias_linhas(self) -> None:
        arvore = {
            "services/agr/src/kamba_agr/api_interna.py": (
                "def f(desfecho):\n"
                '    estado = 404 if desfecho == "recusado" else 200\n'
                "    return JSONResponse({}, status_code=estado)\n"
                "def g():\n"
                '    raise HTTPException(401, "x")\n'
                "def h(x):\n"
                "    if x:\n"
                '        log.warning("outra_coisa", a=1)\n'
                '    log.info("so_informa")\n'
                "    return JSONResponse({}, 503)\n"
                "def i():\n"
                '    log.info("recusa", motivo="tecto")\n'
                "    return JSONResponse({}, 503)\n"
            ),
            "services/worker-canal/src/a.ts": (
                "app.post('/x', async (c) => {\n"
                "  const v = 1;\n"
                "  return c.json(\n"
                '    { error: "a, b" },\n'
                "    400,\n"
                "  );\n"
                "});\n"
                "const z = v.ok ? c.json({ ok: true }, 200) : c.json({ e: 1 }, 401);\n"
            ),
        }
        achados = recusas.verificar(arvore)
        self.assertEqual([a.split(" ")[0] for a in achados], [
            "services/agr/src/kamba_agr/api_interna.py:3", "services/agr/src/kamba_agr/api_interna.py:5",
            "services/agr/src/kamba_agr/api_interna.py:10",
            "services/worker-canal/src/a.ts:3", "services/worker-canal/src/a.ts:8",
        ])

    def test_o_ambito_e_o_do_g3_mais_o_gwy(self) -> None:
        self.assertTrue(recusas.no_ambito("services/worker-canal/src/hnd.ts"))
        self.assertTrue(recusas.no_ambito("services/gwy/src/webhook.ts"))
        self.assertFalse(recusas.no_ambito("services/onboarding-web/src/rotas.ts"))


class TestCli(unittest.TestCase):
    def test_o_canario_sai_0_e_falha_se_uma_nao_morder(self) -> None:
        self.assertEqual(_correr("canario")[0], 0)
        with mock.patch.object(ids, "CANARIO", {}):
            codigo, saida = _correr("canario")
        self.assertEqual(codigo, 1)
        self.assertIn("ids: 0 achado(s)", saida)

    def test_codigos_de_saida(self) -> None:
        arvore = {"services/agr/src/a.py": "import hashlib\ndef f(x_seq):\n    return hashlib.sha256(str(x_seq).encode())\n"}
        with mock.patch.object(fontes, "do_produto", return_value=arvore):
            self.assertEqual(_correr("--root", str(ROOT), "check", "ids")[0], 1)
            codigo, saida = _correr("--root", str(ROOT), "check", "--aviso", "ids")
            self.assertEqual(codigo, 0)
            self.assertIn("AVISO, nao bloqueia", saida)
        with mock.patch.object(fontes, "do_produto", return_value={}):
            self.assertEqual(_correr("--root", str(ROOT), "check", "palavras")[0], 1)  # fontes desaparecidas
        with mock.patch.object(fontes, "do_produto", side_effect=OSError("sem git")):
            self.assertEqual(_correr("--root", str(ROOT), "check")[0], 2)
            self.assertEqual(_correr("--root", str(ROOT), "check", "--aviso")[0], 0)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            _correr("--root", str(ROOT), "check", "nada")

    def test_o_repositorio_le_se(self) -> None:
        # Sem `--aviso`, um 2 e «nao se leu» e um 0/1 e «leu-se»: e isso que se exige.
        codigo, saida = _correr("--root", str(ROOT), "check")
        self.assertIn(codigo, (0, 1), saida)
        self.assertIn("lint_cliente (E4):", saida)


if __name__ == "__main__":
    unittest.main()
