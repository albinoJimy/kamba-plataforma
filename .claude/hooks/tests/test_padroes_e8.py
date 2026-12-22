"""Ensaio do hook dos padroes P1 e P3 (KAM-345).

Corre-se da raiz: python -m unittest discover -s .claude/hooks/tests
Cada caso que morde tem o par que passa; a raiz e um directorio temporario, para
medir o aviso (componente ausente) e a recusa (componente presente).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "padroes_e8.py"
sys.path.insert(0, str(HOOK.parent))
import padroes_e8 as h  # noqa: E402

# O caso de 2026-12-14, tal como estava em services/agr/.../vendedor/nos.py.
HANDOFF_ID = (
    "def _handoff_id(estado):\n"
    "    cru = f\"{estado['thread_id']}:{int(estado.get('handoff_seq') or 0)}\"\n"
    "    return hashlib.sha256(cru.encode()).hexdigest()\n"
)
NOS = "services/agr/src/kamba_agr/verticais/vendedor/passagem.py"
CHR = "packages/core-ts/src/chr/chr.ts"


def edit(caminho, novo, antigo="x = 1\n"):
    return {"tool_name": "Edit", "tool_input": {"file_path": caminho, "old_string": antigo, "new_string": novo}}


def write(caminho, conteudo):
    return {"tool_name": "Write", "tool_input": {"file_path": caminho, "content": conteudo}}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def criar(self, rel, texto="# componente\n"):
        p = self.raiz / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")

    def avaliar(self, entrada):
        # Os caminhos chegam absolutos ao hook, como o Claude Code os manda.
        entrada["tool_input"]["file_path"] = str(self.raiz / entrada["tool_input"]["file_path"])
        return h.avaliar(entrada, self.raiz)


class TestP1(Base):
    def test_o_handoff_id_do_vendedor_morde_em_aviso(self):
        decisao, msg = self.avaliar(edit(NOS, HANDOFF_ID))
        self.assertEqual(decisao, "aviso")
        self.assertIn("P1", msg)
        self.assertIn("handoff_seq", msg)
        self.assertIn("ADR-L015", msg)

    def test_com_o_id_estavel_de_python_recusa(self):
        self.criar(h.ID_ESTAVEL[".py"])
        decisao, msg = self.avaliar(edit(NOS, HANDOFF_ID))
        self.assertEqual(decisao, "deny")
        self.assertIn("id_estavel", msg)

    def test_o_id_estavel_de_python_nao_liga_a_recusa_em_ts(self):
        self.criar(h.ID_ESTAVEL[".py"])
        novo = "const id = createHash('sha256').update(`${t}:${estado.turn_seq}`).digest('hex');\n"
        decisao, _ = self.avaliar(edit(CHR, novo))
        self.assertEqual(decisao, "aviso")
        self.criar(h.ID_ESTAVEL[".ts"])
        decisao, _ = self.avaliar(edit(CHR, novo))
        self.assertEqual(decisao, "deny")

    def test_estado_get_na_janela_morde(self):
        novo = "cru = f\"{estado.get('thread_id')}\"\n\n\nx = hashlib.sha256(cru.encode())\n"
        self.assertEqual(self.avaliar(edit(NOS, novo))[0], "aviso")

    def test_semente_imutavel_passa(self):
        novo = "cru = f\"{wamid}:{turn_id}\"\nreturn hashlib.sha256(cru.encode()).hexdigest()\n"
        self.assertIsNone(self.avaliar(edit(NOS, novo)))

    def test_contador_longe_do_sha256_passa(self):
        novo = "n = handoff_seq + 1\n" + "pass\n" * 8 + "d = hashlib.sha256(wamid.encode())\n"
        self.assertIsNone(self.avaliar(edit(NOS, novo)))

    def test_a_docstring_que_descreve_o_caso_passa(self):
        novo = '"""O id era `sha256(thread_id:handoff_seq)` e colidia."""\n'
        self.assertIsNone(self.avaliar(edit(NOS, novo)))

    def test_o_caso_antigo_que_ja_estava_no_texto_passa(self):
        # Mexer a volta do caso antigo nao e escreve-lo; a recusa e para o novo.
        self.assertIsNone(self.avaliar(edit(NOS, HANDOFF_ID + "\n# nota\n", antigo=HANDOFF_ID)))
        self.criar(NOS, HANDOFF_ID)
        self.assertIsNone(self.avaliar(write(NOS, HANDOFF_ID + "\nX = 1\n")))

    def test_ensaios_e_markdown_ficam_de_fora(self):
        self.assertIsNone(self.avaliar(edit("services/agr/tests/test_nos.py", HANDOFF_ID)))
        self.assertIsNone(self.avaliar(edit("packages/core-ts/src/chr/chr.test.ts", HANDOFF_ID)))
        self.assertIsNone(self.avaliar(edit("docs/analises/ANALISE-99.md", HANDOFF_ID)))

    def test_multiedit_ve_cada_troca(self):
        entrada = {
            "tool_name": "MultiEdit",
            "tool_input": {
                "file_path": NOS,
                "edits": [{"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": HANDOFF_ID}],
            },
        }
        self.assertEqual(self.avaliar(entrada)[0], "aviso")


class TestP1FormasDoHash(Base):
    """Os falsos negativos da revisao adversarial do KAM-345, cada um a morder."""

    def test_cada_forma_de_hash_morde(self):
        formas = {
            "sha256 importado": "from hashlib import sha256\nh = sha256(f'{t}:{handoff_seq}'.encode())\n",
            "hashlib.new": "h = hashlib.new('sha256', str(estado.get('handoff_seq')).encode())\n",
            "sha1": "h = hashlib.sha1(f'{t}:{handoff_seq}'.encode())\n",
            "uuid5": "h = uuid5(NS, f'{t}:{handoff_seq}')\n",
        }
        for nome, novo in formas.items():
            with self.subTest(nome):
                self.assertEqual(self.avaliar(edit(NOS, novo))[0], "aviso")
        for nome, novo in {
            "crase": "const h = createHash(`sha256`).update(String(state.handoffSeq));\n",
            "maiusculas": "const h = createHash('SHA256').update(`${t}:${turn_seq}`);\n",
        }.items():
            with self.subTest(nome):
                self.assertEqual(self.avaliar(edit(CHR, novo))[0], "aviso")

    def test_uma_copia_do_caso_antigo_ao_lado_dele_morde(self):
        copia = HANDOFF_ID.replace("_handoff_id", "_draft_id").replace("handoff_seq", "draft_seq")
        self.assertEqual(self.avaliar(edit(NOS, HANDOFF_ID + copia, antigo=HANDOFF_ID))[0], "aviso")
        self.criar(NOS, HANDOFF_ID)
        self.assertEqual(self.avaliar(write(NOS, HANDOFF_ID + copia))[0], "aviso")

    def test_fora_do_produto_nao_morde(self):
        self.assertIsNone(self.avaliar(edit("tools/compra_real/base.py", HANDOFF_ID + 'MSG_X = "y"\n')))
        self.assertIsNone(self.avaliar(edit("db/mutacoes.py", HANDOFF_ID)))

    def test_num_worktree_a_raiz_e_a_do_worktree(self):
        self.criar(h.ID_ESTAVEL[".py"])  # na arvore principal, nao no worktree
        decisao, msg = self.avaliar(edit(".claude/worktrees/w1/" + NOS, HANDOFF_ID))
        self.assertEqual(decisao, "aviso")
        self.assertIn(NOS + " deriva", msg)
        self.criar(".claude/worktrees/w1/" + h.ID_ESTAVEL[".py"])
        self.assertEqual(self.avaliar(edit(".claude/worktrees/w1/" + NOS, HANDOFF_ID))[0], "deny")


class TestP3(Base):
    def test_constante_que_nao_e_texto_passa(self):
        self.assertIsNone(self.avaliar(edit(NOS, "TEXTO_MAXIMO = 4096\n")))
        self.assertIsNone(self.avaliar(edit(CHR, "export const TEXTO_MAXIMO: number = 4096;\n")))

    def test_os_textos_ao_lojista_ficam_de_fora(self):
        dono = "services/agr/src/kamba_agr/verticais/dono/nos.py"
        self.assertIsNone(self.avaliar(edit(dono, 'MSG_STOCK = "Acabou o stock."\n')))


    def test_constante_nova_em_python_morde_em_aviso(self):
        decisao, msg = self.avaliar(edit(NOS, 'MSG_PAUSA = "A loja vai responder."\n'))
        self.assertEqual(decisao, "aviso")
        self.assertIn("MSG_PAUSA", msg)
        self.assertIn("accao_seguinte", msg)

    def test_constante_nova_em_ts_morde_e_com_catalogo_recusa(self):
        novo = "export const TEXTO_PARAR: string = 'Deixou de receber mensagens.';\n"
        self.assertEqual(self.avaliar(edit(CHR, novo))[0], "aviso")
        self.criar(h.CATALOGO_FONTE, "textos: []\n")
        decisao, msg = self.avaliar(edit(CHR, novo))
        self.assertEqual(decisao, "deny")
        self.assertIn("TEXTO_PARAR", msg)

    def test_mudar_o_texto_de_uma_constante_que_ja_existe_passa(self):
        antigo = 'MSG_PAUSA = "A loja vai responder."\n'
        self.assertIsNone(self.avaliar(edit(NOS, 'MSG_PAUSA = "A loja responde ate amanha."\n', antigo=antigo)))
        self.criar(NOS, antigo)
        self.assertIsNone(self.avaliar(write(NOS, antigo + "x = 1\n")))

    def test_comparacao_e_uso_nao_sao_definicao(self):
        novo = "if texto == MSG_PAUSA:\n    enviar(TEXTO_PARAR)\nMSG_PAUSA == x\n"
        self.assertIsNone(self.avaliar(edit(NOS, novo)))

    def test_os_gerados_do_catalogo_definem_por_direito(self):
        self.criar(h.CATALOGO_FONTE, "textos: []\n")
        self.assertIsNone(self.avaliar(write(h.CATALOGO_GERADOS[1], "export const TEXTO_PARAR = 'x';\n")))

    def test_os_dois_padroes_juntos_dao_uma_mensagem_com_os_dois(self):
        self.criar(h.CATALOGO_FONTE, "textos: []\n")
        decisao, msg = self.avaliar(edit(NOS, HANDOFF_ID + 'MSG_X = "y"\n'))
        self.assertEqual(decisao, "deny")  # o P3 recusa e o P1 vai como aviso na mesma mensagem
        self.assertIn("P1", msg)
        self.assertIn("P3", msg)


class TestProcesso(unittest.TestCase):
    """O hook como o Claude Code o corre: JSON no stdin, JSON no stdout, sempre 0."""

    def correr(self, stdin, raiz):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": raiz}
        return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)

    def test_recusa_aviso_e_nada(self):
        with tempfile.TemporaryDirectory() as raiz:
            ficheiro = str(Path(raiz) / NOS)
            r = self.correr(json.dumps(edit(ficheiro, HANDOFF_ID)), raiz)
            self.assertEqual(r.returncode, 0)
            self.assertTrue(r.stdout.isascii())  # o stdout do Windows nao e UTF-8
            saida = json.loads(r.stdout)
            self.assertIn("systemMessage", saida)
            self.assertIn("\u00a7P1", saida["systemMessage"])
            self.assertNotIn("permissionDecision", saida["hookSpecificOutput"])  # nunca autoriza

            alvo = Path(raiz) / h.ID_ESTAVEL[".py"]
            alvo.parent.mkdir(parents=True)
            alvo.write_text("# x\n", encoding="utf-8")
            saida = json.loads(self.correr(json.dumps(edit(ficheiro, HANDOFF_ID)), raiz).stdout)
            self.assertEqual(saida["hookSpecificOutput"]["permissionDecision"], "deny")

            r = self.correr(json.dumps(edit(ficheiro, "x = 2\n")), raiz)
            self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_entrada_ilegivel_deixa_passar_e_diz_no_stderr(self):
        with tempfile.TemporaryDirectory() as raiz:
            r = self.correr("{nao e json", raiz)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertIn("ilegivel", r.stderr)


if __name__ == "__main__":
    unittest.main()
