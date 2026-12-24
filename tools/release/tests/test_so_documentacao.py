"""Uma fusao so de documentacao nao publica nem instala em `staging` (KAM-467), e mais nenhuma se salta.

O risco e ao contrario: um caminho a mais no `paths-ignore` deixava codigo fundido por instalar, sem erro nenhum. Por
isso cada caminho ignorado tem de estar fora de todas as imagens: nenhum `COPY` dos Dockerfiles o traz, e o `git archive`
da imagem do runner, que copia a arvore inteira, exclui-o.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import unittest

from k3s_instalacao import imagens
from release.tests.apoio import RAIZ
from supply_chain import compose

WORKFLOW = RAIZ / ".github/workflows/release.yaml"
#: O unico que copia o contexto inteiro: o contexto dele e a saida do `git archive` do workflow.
RUNNER = "infra/release/Dockerfile"


def ignorados(texto: str) -> list[str]:
    """Os caminhos do `on.push.paths-ignore`, sem o `/**` final."""
    push = re.search(r"^  push:\n((?:    .*\n|\s*\n|\s*#.*\n)+)", texto, re.M)
    depois = push.group(1).split("    paths-ignore:\n", 1) if push else []
    if len(depois) != 2:
        raise AssertionError("o `push` do release.yaml nao tem `paths-ignore`")
    lidos = []
    for linha in depois[1].splitlines():
        # Um comentario ou uma linha vazia nao acabam a lista: o GitHub continua a le-la.
        if not linha.strip() or linha.lstrip().startswith("#"):
            continue
        item = re.fullmatch(r"      - (['\"]?)([^'\"#\s]+)\1", linha)
        if item is None:
            raise AssertionError(f"linha por reconhecer no `paths-ignore`: {linha!r}")
        lidos.append(item.group(2).removesuffix("/**"))
    return lidos


def excluidos_do_runner(texto: str) -> list[str]:
    arquivo = re.search(r"git archive --format=tar HEAD -- (.*?) \|", texto)
    if arquivo is None:
        raise AssertionError("a arvore do runner ja nao sai do `git archive`: reveja o `paths-ignore`")
    return [a.removeprefix(":(exclude)") for a in shlex.split(arquivo.group(1)) if a.startswith(":(exclude)")]


def dockerfiles() -> set[str]:
    """Os mesmos que o job `plano` constroi: os do compose de producao e os da instalacao no k3s."""
    lido = compose.ler(RAIZ / "infra/compose/docker-compose.prod.yml", RAIZ)
    doc = lido.documento
    de_producao = {
        doc.resolver(doc.mapa(doc.resolver(chaves["build"]))["dockerfile"]).texto()
        for _no, chaves in lido.servicos.values() if "build" in chaves
    }
    return de_producao | set(imagens.dockerfiles(RAIZ))


def origens(dockerfile: str) -> list[str]:
    """O que os `COPY` e `ADD` trazem do contexto (os `--from` vem de outro andar)."""
    texto = (RAIZ / dockerfile).read_text(encoding="utf-8").replace("\\\n", " ")
    saida = []
    for linha in texto.splitlines():
        partes = linha.split()
        if "type=bind" in linha or re.match(r"(COPY|ADD)\s.*\[", linha.strip(), re.I):
            raise AssertionError(f"{dockerfile}: forma que este ensaio nao le: {linha}")
        if partes and partes[0].upper() in ("COPY", "ADD") and not any(p.startswith("--from=") for p in partes):
            saida += [p.removeprefix("./").rstrip("/") for p in partes[1:-1] if not p.startswith("--")]
    return saida


def tocam(origem: str, ignorado: str) -> bool:
    """O `COPY` traz alguma coisa do caminho ignorado? Um `*` conta ate a primeira parte fixa, dos dois lados."""
    if "*" in ignorado:
        ignorado = ignorado.split("*")[0].rstrip("/")
        if not ignorado:
            return True
    fixa = origem.split("*")[0]
    if "*" in origem:
        return ignorado.startswith(fixa) or fixa.startswith(ignorado + "/")
    return origem in ("", ".") or origem == ignorado or origem.startswith(ignorado + "/") or ignorado.startswith(origem + "/")


class TestSoDocumentacao(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.texto = WORKFLOW.read_text(encoding="utf-8")
        cls.ignorados = ignorados(cls.texto)

    def test_a_lista_e_esta(self) -> None:
        self.assertEqual(self.ignorados, ["docs", "specs", "README.md"])

    def test_nenhuma_imagem_traz_um_caminho_ignorado(self) -> None:
        lidos = dockerfiles()
        self.assertGreaterEqual(len(lidos), 7)
        self.assertNotIn(RUNNER, lidos)
        for dockerfile in sorted(lidos):
            trazidos = origens(dockerfile)
            self.assertTrue(trazidos, dockerfile)
            for origem in trazidos:
                for ignorado in self.ignorados:
                    with self.subTest(dockerfile=dockerfile, origem=origem, ignorado=ignorado):
                        self.assertFalse(tocam(origem, ignorado))

    def test_a_arvore_do_runner_nao_os_leva(self) -> None:
        self.assertEqual(set(self.ignorados) - set(excluidos_do_runner(self.texto)), set())

    def test_a_exclusao_do_git_so_tira_o_que_diz(self) -> None:
        """O `README.md` excluido e o da raiz: os das pastas de codigo continuam na arvore."""
        feito = subprocess.run(
            ["git", "ls-files", "--", ".", *(f":(exclude){c}" for c in self.ignorados)],
            cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", check=True,
        )
        ficam = feito.stdout.splitlines()
        self.assertFalse([f for f in ficam if f == "README.md" or f.startswith(("docs/", "specs/"))])
        self.assertIn("tools/README.md", ficam)
        self.assertIn("db/migrations/README.md", ficam)

    def test_um_caminho_que_entra_numa_imagem_e_apanhado(self) -> None:
        """A lista errada mais provavel: «e Markdown, logo e documentacao»."""
        trazidos = [o for d in dockerfiles() for o in origens(d)]
        for errado in ("**/*.md", "packages/**/*.md", "services", "registry", "policy", "db/migrations"):
            with self.subTest(errado=errado):
                texto = self.texto.replace("      - README.md\n", f"      - README.md\n      - '{errado}'\n", 1)
                self.assertIn(errado, ignorados(texto))
                self.assertTrue(any(tocam(o, errado) for o in trazidos))

    def test_um_comentario_nao_esconde_o_resto_da_lista(self) -> None:
        for meio in ("      # os servicos\n", "\n", "# a margem\n"):
            with self.subTest(meio=meio):
                texto = self.texto.replace("      - README.md\n", f"      - README.md\n{meio}      - services/**\n", 1)
                self.assertIn("services", ignorados(texto))

    def test_o_ensaio_ve_um_caminho_a_mais(self) -> None:
        self.assertTrue(any(tocam(o, "registry") for o in origens("services/agr/Dockerfile")))
        self.assertTrue(any(tocam(o, "db/migrations") for o in origens("db/Dockerfile")))
        self.assertTrue(tocam("db/*.py", "db/loja_staging.py"))
        self.assertTrue(tocam(".", "docs"))


if __name__ == "__main__":
    unittest.main()
