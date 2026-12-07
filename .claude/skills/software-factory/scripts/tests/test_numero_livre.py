"""O numero livre (KAM-114): as quatro fontes simuladas, sem rede, `gh` nem `git`."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fonte  # noqa: E402
import lote  # noqa: E402
import numero_livre as nl  # noqa: E402

DIA = 86400
AGORA = 1_800_000_000.0


class Leitor:
    def __init__(self, indice: str | None) -> None:
        self.indice = indice

    def ler(self, caminho: str) -> str | None:
        return self.indice if caminho == "specs/INDICE.md" else None

    def listar(self, pasta: str) -> list[str]:
        return []


def linha(ticket: str) -> str:
    return f"| {ticket} | t | chore | S | P2 | 0 | — |"


def pr(numero: int, titulo: str, ramo: str) -> dict:
    return {"number": numero, "title": titulo, "headRefName": ramo, "files": []}


class TestMaiorDaMain(unittest.TestCase):
    def test_o_seccao_4_fora_de_ordem_da_o_maior_e_nao_a_ultima_linha(self) -> None:
        """Agrupado por epic: o `tail -1` sem ordenar deu o KAM-127 com o 165 na main."""
        indice = "\n## 4. Backlog\n\n" + "\n".join(linha(t) for t in ("KAM-100", "KAM-165", "KAM-127"))
        self.assertEqual(nl.maior_da_main(Leitor(indice)), 165)

    def test_sem_linhas_no_seccao_4_falha_alto(self) -> None:
        with self.assertRaisesRegex(fonte.FalhaDoGit, "§4"):
            nl.maior_da_main(Leitor(None))
        with self.assertRaisesRegex(fonte.FalhaDoGit, "§4"):
            nl.maior_da_main(Leitor("# INDICE sem o titulo\n" + linha("KAM-100")))


class TestRemotas(unittest.TestCase):
    def test_pr_renumerado_conta_o_titulo_e_nao_o_ramo(self) -> None:
        """Titulo KAM-110, ramo ainda KAM-109: o 109 esta livre, e e o menor."""
        prs = [pr(9, "fix(KAM-110): x", "feature/KAM-109-x")]
        pares = lote.reclamacoes(prs, ["feature/KAM-109-x", "feature/KAM-111-y", "main"])
        self.assertEqual(pares, [("KAM-110", "PR #9"), ("KAM-111", "ramo remoto feature/KAM-111-y")])
        livre, _, origens = nl.medir(108, pares, [])
        self.assertEqual(livre, 109)
        self.assertEqual(sorted(origens), [110, 111])

    def test_o_ramo_local_que_segue_o_pr_renumerado_tambem_nao_conta(self) -> None:
        prs = [pr(9, "fix(KAM-110): x", "feature/KAM-109-x")]
        locais = [("kam-109", "feature/KAM-109-x", "ramo local kam-109", AGORA),
                  ("feature/KAM-109-x", "", "ramo local feature/KAM-109-x", AGORA)]
        self.assertEqual(nl.reclamacoes_locais(locais, prs, AGORA), [])

    def test_o_ramo_local_novo_sobre_a_cabeca_de_outro_pr_conta(self) -> None:
        """Quem integra sobre a cabeca da fila: `checkout -b KAM-118 publico/<cabeca do 112>`."""
        prs = [pr(354, "feat(KAM-112): y", "feature/KAM-112-y")]
        locais = [("feature/KAM-118-novo", "feature/KAM-112-y", "ramo local feature/KAM-118-novo", AGORA)]
        self.assertEqual([t for t, _, _ in nl.reclamacoes_locais(locais, prs, AGORA)], ["KAM-118"])

    def test_um_intervalo_no_titulo_reclama_os_do_meio_com_marca(self) -> None:
        """O #351: «(KAM-113 a KAM-116)» reclama o 114 e o 115, marcados como do intervalo."""
        prs = [pr(351, "docs(KAM-113): abre (KAM-113 a KAM-116)", "feature/KAM-113-ecc")]
        pares = lote.reclamacoes(prs, [])
        self.assertEqual(pares, [("KAM-113", "PR #351"), ("KAM-116", "PR #351"),
                                 ("KAM-114", "PR #351 (do intervalo no titulo)"),
                                 ("KAM-115", "PR #351 (do intervalo no titulo)")])
        self.assertEqual(nl.medir(113, pares, [])[:2], (117, 114))

    def test_uma_renumeracao_com_a_nao_toma_o_do_meio_sem_aviso(self) -> None:
        """O KAM-241: «passa de KAM-249 a KAM-251» — o 250 nao e de ninguem."""
        pares = lote.reclamacoes([pr(1, "docs(KAM-241): passa de KAM-249 a KAM-251", "b")], [])
        self.assertIn(("KAM-250", "PR #1 (do intervalo no titulo)"), pares)
        self.assertEqual(nl.medir(248, pares, [])[:2], (252, 250))

    def test_as_formas_do_intervalo_e_da_lista(self) -> None:
        def tickets(titulo: str) -> dict[str, bool]:
            return dict(lote.do_titulo(titulo))
        lista = {"KAM-114": False, "KAM-115": False, "KAM-116": False}
        self.assertEqual(tickets("x (KAM-114/115/116)"), lista)
        meio = {"KAM-114": False, "KAM-115": True, "KAM-116": False}
        self.assertEqual(tickets("x KAM-114–116"), meio)
        self.assertEqual(tickets("x KAM-114 - KAM-116"), meio)
        self.assertEqual(tickets("x KAM-114..KAM-116"), meio)
        self.assertEqual(len(tickets("KAM-100 a KAM-150")), 51)
        self.assertEqual(len(tickets("KAM-100 a KAM-151")), 2)
        self.assertEqual(tickets("KAM-300 a 100 ms"), {"KAM-300": False})

    def test_os_numeros_da_main_e_abaixo_nao_aparecem(self) -> None:
        livre, _, origens = nl.medir(111, [("KAM-050", "PR #1"), ("KAM-111", "PR #2")], [])
        self.assertEqual((livre, origens), (112, {}))


class TestLocais(unittest.TestCase):
    def test_ramo_so_local_recente_reclama_sem_aviso(self) -> None:
        locais = [("claude/kam-112-x", "", "ramo local claude/kam-112-x", int(AGORA - 2 * DIA))]
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        self.assertEqual(len(pares), 1)
        ticket, origem, abandonado = pares[0]
        self.assertEqual(ticket, "KAM-112")
        self.assertFalse(abandonado)
        self.assertNotIn("ABANDONADO", origem)
        self.assertIn("ultimo commit", origem)
        self.assertEqual(nl.medir(111, [], pares)[:2], (113, 113))

    def test_ramo_so_local_antigo_reclama_com_aviso(self) -> None:
        locais = [("fix/KAM-112-y", "", "ramo local fix/KAM-112-y", int(AGORA - 10 * DIA))]
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        ticket, origem, abandonado = pares[0]
        self.assertTrue(abandonado)
        self.assertIn("POSSIVELMENTE ABANDONADO (10 dias", origem)
        livre, sem_abandonados, origens = nl.medir(111, [], pares)
        self.assertEqual((livre, sem_abandonados), (113, 112))
        self.assertIn(origem, origens[112])

    def test_sete_dias_ainda_nao_e_abandono(self) -> None:
        locais = [("KAM-112", "", "ramo local KAM-112", int(AGORA - 7 * DIA))]
        self.assertFalse(nl.reclamacoes_locais(locais, [], AGORA)[0][2])

    def test_os_ramos_e_os_worktrees_lidos_do_git(self) -> None:
        """O ramo do worktree vem do HEAD dele, e nao do nome da pasta."""
        with tempfile.TemporaryDirectory() as comum:
            for pasta, cabeca in (("kam-109-velho", "ref: refs/heads/claude/kam-112-novo\n"),
                                  ("solto", "0123456789abcdef\n"),
                                  ("orfao", "ref: refs/heads/fix/KAM-114-orfao\n")):
                (Path(comum) / "worktrees" / pasta).mkdir(parents=True)
                (Path(comum) / "worktrees" / pasta / "HEAD").write_text(cabeca, encoding="utf-8")
            respostas = {
                "for-each-ref": "claude/kam-112-novo\t\t1799990000\nfeature/KAM-113-z\tfeature/KAM-113-z\t1799000000\n",
                "rev-parse": comum + "\n",
            }
            with mock.patch.object(fonte, "git", side_effect=lambda *a, **k: respostas[a[0]]) as git:
                locais = nl.ramos_locais()
        # O comando mede-se: o upstream sem `refs/remotes/<remoto>/`, e so os `refs/heads`.
        git.assert_any_call("for-each-ref", "--format=%(refname:short)%09%(upstream:lstrip=3)"
                            "%09%(committerdate:unix)", "refs/heads")
        self.assertEqual(locais, [
            ("claude/kam-112-novo", "", "ramo local claude/kam-112-novo (worktree kam-109-velho)", 1799990000),
            ("feature/KAM-113-z", "feature/KAM-113-z", "ramo local feature/KAM-113-z", 1799000000),
            # Sem commits (`--orphan`): o `for-each-ref` nao o ve, so o HEAD do worktree.
            ("fix/KAM-114-orfao", "", "ramo local fix/KAM-114-orfao (worktree orfao)", None),
        ])
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        self.assertEqual([t for t, _, _ in pares], ["KAM-112", "KAM-113", "KAM-114"])
        self.assertFalse(pares[2][2])


class TestFonteEmFalha(unittest.TestCase):
    def correr_main(self, **falhas: Exception) -> tuple[int, str, str]:
        alvos = {"maior": (nl, "maior_da_main", 111), "prs": (lote, "prs_abertos", []),
                 "remotos": (lote, "ramos_remotos", []), "locais": (nl, "ramos_locais", [])}
        patches = [mock.patch.object(fonte, "Arvore")]
        patches += [mock.patch.object(m, f, side_effect=falhas[k]) if k in falhas
                    else mock.patch.object(m, f, return_value=v)
                    for k, (m, f, v) in alvos.items()]
        for p in patches:
            p.start()
        try:
            saida, erro = io.StringIO(), io.StringIO()
            with redirect_stdout(saida), redirect_stderr(erro):
                codigo = nl.main(["--sem-fetch"])
        finally:
            for p in patches:
                p.stop()
        return codigo, saida.getvalue(), erro.getvalue()

    def test_sem_falhas_da_um_numero(self) -> None:
        codigo, saida, _ = self.correr_main()
        self.assertEqual(codigo, 0)
        self.assertIn("LIVRE: KAM-112", saida)

    def test_cada_fonte_em_falha_diz_qual_e_nao_da_numero(self) -> None:
        for chave, texto in (("prs", "titulos dos PR"), ("remotos", "ls-remote"),
                             ("locais", "ramos locais"), ("maior", "§4")):
            with self.subTest(chave):
                codigo, saida, erro = self.correr_main(**{chave: fonte.FalhaDoGit(texto)})
                self.assertEqual(codigo, 2)
                self.assertNotIn("LIVRE", saida)
                self.assertIn(f"FONTE EM FALHA — {texto}", erro)

    def test_sem_gh_instalado_a_falha_nomeia_a_fonte(self) -> None:
        with mock.patch.object(fonte, "correr", side_effect=FileNotFoundError("gh")):
            with self.assertRaisesRegex(fonte.FalhaDoGit, "titulos dos PR"):
                lote.prs_abertos()

    def test_sem_rede_o_ls_remote_nomeia_a_fonte(self) -> None:
        with mock.patch.object(fonte, "git", side_effect=fonte.FalhaDoGit("saiu com 128")):
            with self.assertRaisesRegex(fonte.FalhaDoGit, "ls-remote publico"):
                lote.ramos_remotos()

    def test_o_fetch_em_falha_nomeia_o_seccao_4(self) -> None:
        with mock.patch.object(fonte, "actualizar_base", side_effect=fonte.FalhaDoGit("sem rede")):
            saida, erro = io.StringIO(), io.StringIO()
            with redirect_stdout(saida), redirect_stderr(erro):
                self.assertEqual(nl.main([]), 2)
        self.assertIn("§4 da publico/main (fetch)", erro.getvalue())
        self.assertEqual(saida.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
