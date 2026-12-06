"""O numero livre (KAM-314): as quatro fontes simuladas, sem rede, `gh` nem `git`."""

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


class TestRemotas(unittest.TestCase):
    def test_pr_renumerado_conta_o_titulo_e_nao_o_ramo(self) -> None:
        """Titulo KAM-310, ramo ainda KAM-309: o 309 esta livre, e e o menor."""
        prs = [pr(9, "fix(KAM-310): x", "feature/KAM-309-x")]
        pares = lote.reclamacoes(prs, ["feature/KAM-309-x", "feature/KAM-311-y", "main"])
        self.assertEqual(pares, [("KAM-310", "PR #9"), ("KAM-311", "ramo remoto feature/KAM-311-y")])
        livre, _, origens = nl.medir(308, pares, [])
        self.assertEqual(livre, 309)
        self.assertEqual(sorted(origens), [310, 311])

    def test_o_ramo_local_que_segue_o_pr_renumerado_tambem_nao_conta(self) -> None:
        prs = [pr(9, "fix(KAM-310): x", "feature/KAM-309-x")]
        locais = [("kam-309", "feature/KAM-309-x", "ramo local kam-309", AGORA),
                  ("feature/KAM-309-x", "", "ramo local feature/KAM-309-x", AGORA)]
        self.assertEqual(nl.reclamacoes_locais(locais, prs, AGORA), [])

    def test_um_intervalo_no_titulo_reclama_os_do_meio(self) -> None:
        """O #351: «(KAM-313 a KAM-316)» reclama o 314 e o 315."""
        prs = [pr(351, "docs(KAM-313): abre (KAM-313 a KAM-316)", "feature/KAM-313-ecc")]
        self.assertEqual([t for t, _ in lote.reclamacoes(prs, [])],
                         ["KAM-313", "KAM-316", "KAM-314", "KAM-315"])

    def test_os_numeros_da_main_e_abaixo_nao_aparecem(self) -> None:
        livre, _, origens = nl.medir(311, [("KAM-200", "PR #1"), ("KAM-311", "PR #2")], [])
        self.assertEqual((livre, origens), (312, {}))


class TestLocais(unittest.TestCase):
    def test_ramo_so_local_recente_reclama_sem_aviso(self) -> None:
        locais = [("claude/kam-312-x", "", "ramo local claude/kam-312-x", int(AGORA - 2 * DIA))]
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        self.assertEqual(len(pares), 1)
        ticket, origem, abandonado = pares[0]
        self.assertEqual(ticket, "KAM-312")
        self.assertFalse(abandonado)
        self.assertNotIn("ABANDONADO", origem)
        self.assertIn("ultimo commit", origem)
        self.assertEqual(nl.medir(311, [], pares)[:2], (313, 313))

    def test_ramo_so_local_antigo_reclama_com_aviso(self) -> None:
        locais = [("fix/KAM-312-y", "", "ramo local fix/KAM-312-y", int(AGORA - 10 * DIA))]
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        ticket, origem, abandonado = pares[0]
        self.assertTrue(abandonado)
        self.assertIn("POSSIVELMENTE ABANDONADO (10 dias", origem)
        livre, sem_abandonados, origens = nl.medir(311, [], pares)
        self.assertEqual((livre, sem_abandonados), (313, 312))
        self.assertIn(origem, origens[312])

    def test_sete_dias_ainda_nao_e_abandono(self) -> None:
        locais = [("KAM-312", "", "ramo local KAM-312", int(AGORA - 7 * DIA))]
        self.assertFalse(nl.reclamacoes_locais(locais, [], AGORA)[0][2])

    def test_os_ramos_e_os_worktrees_lidos_do_git(self) -> None:
        """O ramo do worktree vem do HEAD dele, e nao do nome da pasta."""
        with tempfile.TemporaryDirectory() as comum:
            for pasta, cabeca in (("kam-309-velho", "ref: refs/heads/claude/kam-312-novo\n"),
                                  ("solto", "0123456789abcdef\n"),
                                  ("orfao", "ref: refs/heads/fix/KAM-314-orfao\n")):
                (Path(comum) / "worktrees" / pasta).mkdir(parents=True)
                (Path(comum) / "worktrees" / pasta / "HEAD").write_text(cabeca, encoding="utf-8")
            respostas = {
                "for-each-ref": "claude/kam-312-novo\t\t1799990000\nfeature/KAM-313-z\tfeature/KAM-313-z\t1799000000\n",
                "rev-parse": comum + "\n",
            }
            with mock.patch.object(fonte, "git", side_effect=lambda *a, **k: respostas[a[0]]):
                locais = nl.ramos_locais()
        self.assertEqual(locais, [
            ("claude/kam-312-novo", "", "ramo local claude/kam-312-novo (worktree kam-309-velho)", 1799990000),
            ("feature/KAM-313-z", "feature/KAM-313-z", "ramo local feature/KAM-313-z", 1799000000),
            # Sem commits (`--orphan`): o `for-each-ref` nao o ve, so o HEAD do worktree.
            ("fix/KAM-314-orfao", "", "ramo local fix/KAM-314-orfao (worktree orfao)", None),
        ])
        pares = nl.reclamacoes_locais(locais, [], AGORA)
        self.assertEqual([t for t, _, _ in pares], ["KAM-312", "KAM-313", "KAM-314"])
        self.assertFalse(pares[2][2])


class TestFonteEmFalha(unittest.TestCase):
    def correr_main(self, **falhas: Exception) -> tuple[int, str, str]:
        alvos = {"maior": (nl, "maior_da_main", 311), "prs": (lote, "prs_abertos", []),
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
        self.assertIn("LIVRE: KAM-312", saida)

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
