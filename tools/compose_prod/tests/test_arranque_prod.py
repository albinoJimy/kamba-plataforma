"""O compose de `prod` da a cada servico o que o arranque exige (KAM-293).

O que se exige le-se do codigo, e nao se copia: o `gwy` e o `agr` pelos leitores
exactos do KAM-273 (`arranque_staging.py`), e os outros servicos com imagem construida
aqui pelas formas do `arranque_prod.py` (decisao do fundador de 2026-12-03, D2-B). O
que se compara e o `environment:` e o `x-segredos:` de cada servico do
`docker-compose.prod.yml`. Cada comparacao tem o seu canario.

O que precisa de uma pilha a correr esta no `db/ensaio_pilha_prod.py`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from compose_prod.tests import arranque_prod as prod
from compose_prod.tests import arranque_staging as exacto

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
BLOCO = (RAIZ / "specs/EPIC-08_Topologia_Operacao.md").read_text(encoding="utf-8")
DO_TICKET = BLOCO[BLOCO.index("## KAM-293 ") : BLOCO.index("## KAM-294 ")]

#: Os dois de leitor exacto.
EXACTOS = {"gwy": exacto.exigido_pelo_gwy, "agr": exacto.exigido_pelo_agr}

#: KAM-591: os que so leem o `HOST` e a `PORT` pelo `kamba_core`, os dois com omissao.
SEM_AMBIENTE = {"conversor": prod.RAIZ / "services/agr/src/kamba_agr/conversor"}


def _faltas_exactas(compose: str, servico: str) -> list[str]:
    exigido = EXACTOS[servico]()
    segredos = {n for n in exigido if n.startswith("KAMBA_SECRET_")}
    return prod.faltas(compose, servico, exigido - segredos, set(), segredos)


def _bloco_do_servico(compose: str, servico: str) -> str:
    corpo = re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", compose)
    return next(b for b in corpo if b.startswith(f"{servico}:\n"))


def _sem_linha(compose: str, servico: str, nome: str) -> str | None:
    bloco = _bloco_do_servico(compose, servico)
    linha = re.search(rf"(?m)^      {nome}: .*\n", bloco)
    return None if linha is None else compose.replace(bloco, bloco.replace(linha[0], ""))


class TestExactos(unittest.TestCase):
    def test_o_compose_da_ao_gwy_e_ao_agr_o_que_o_arranque_exige(self):
        for servico in EXACTOS:
            with self.subTest(servico):
                self.assertEqual(_faltas_exactas(COMPOSE, servico), [])

    def test_o_ambiente_e_o_de_prod(self):
        self.assertEqual(prod.blocos(COMPOSE, "gwy")[0]["KAMBA_AMBIENTE"], "prod")
        self.assertEqual(prod.blocos(COMPOSE, "agr")[0]["KAMBA_ENV"], "prod")

    def test_os_segredos_vao_pelo_ficheiro(self):
        """A URL da fila leva a senha: vai no `x-segredos:`, com os quatro do cofre."""
        ambiente, ficheiro = prod.blocos(COMPOSE, "gwy")
        self.assertLessEqual({"KAMBA_QUEUE_URL", "KAMBA_SECRET_META_APP_SECRET"}, set(ficheiro))
        self.assertEqual({n for n in ambiente if "SECRET" in n or "QUEUE" in n}, set())

    def test_canario_tirar_cada_variavel_ou_dar_lhe_omissao(self):
        for servico, ler in EXACTOS.items():
            for nome in sorted(ler()):
                sem = _sem_linha(COMPOSE, servico, nome)
                self.assertIsNotNone(sem, (servico, nome))
                with self.subTest(servico=servico, nome=nome, mutacao="sem a linha"):
                    self.assertEqual(_faltas_exactas(sem, servico), [f"{nome}: em falta"])
                bloco = _bloco_do_servico(COMPOSE, servico)
                linha = re.search(rf"(?m)^      {nome}: .*\n", bloco)[0]
                if ":?" not in linha:
                    continue
                with self.subTest(servico=servico, nome=nome, mutacao="com omissao"):
                    frouxo = COMPOSE.replace(bloco, bloco.replace(linha, linha.replace(":?", ":-")))
                    self.assertIn(f"{nome}: com omissao", _faltas_exactas(frouxo, servico))

    def test_canario_um_segredo_no_environment(self):
        bloco = _bloco_do_servico(COMPOSE, "gwy")
        linha = re.search(r"(?m)^      KAMBA_SECRET_META_VERIFY_TOKEN: .*\n", bloco)[0]
        mudado = bloco.replace(linha, "").replace('      KAMBA_AMBIENTE: prod\n', '      KAMBA_AMBIENTE: prod\n' + linha)
        self.assertNotEqual(mudado, bloco)
        self.assertEqual(
            _faltas_exactas(COMPOSE.replace(bloco, mudado), "gwy"),
            ["KAMBA_SECRET_META_VERIFY_TOKEN: segredo no `environment:`"],
        )

    def test_canario_dois_segredos_trocados(self):
        trocado = COMPOSE.replace("${KAMBA_SECRET_META_VERIFY_TOKEN:?", "${KAMBA_SECRET_META_APP_SECRET:?")
        self.assertNotEqual(trocado, COMPOSE)
        self.assertEqual(
            _faltas_exactas(trocado, "gwy"),
            ["KAMBA_SECRET_META_VERIFY_TOKEN: nao e a propria variavel do cofre"],
        )


class TestFormas(unittest.TestCase):
    def test_cobre_todos_os_servicos_com_imagem_construida_aqui(self):
        self.assertEqual(prod.construidos_aqui(COMPOSE), set(prod.ENTRADAS) | set(EXACTOS) | set(SEM_AMBIENTE))
        self.assertEqual(len(prod.ENTRADAS) + len(EXACTOS) + len(SEM_AMBIENTE), 20)

    def test_quem_nao_le_mais_nada_do_ambiente_continua_assim(self):
        for servico, pasta in SEM_AMBIENTE.items():
            with self.subTest(servico):
                codigo = "".join(f.read_text(encoding="utf-8") for f in sorted(pasta.glob("*.py")))
                self.assertIn("def ", codigo)
                self.assertNotRegex(codigo, r"environ|getenv")
                self.assertEqual(re.findall(r"from kamba_core import (.*)", codigo), ["healthz, host, port"])

    def test_canario_um_servico_novo_construido_aqui(self):
        novo = COMPOSE.replace("\n  agr:\n", "\n  agr-novo:\n    build:\n      context: ../..\n  agr:\n", 1)
        self.assertIn("agr-novo", prod.construidos_aqui(novo) - set(prod.ENTRADAS) - set(EXACTOS))

    def test_o_que_se_le_nao_e_vazio(self):
        """Um verde sobre nada nao prova nada: cada servico le pelo menos a sua porta."""
        for servico in prod.ENTRADAS:
            with self.subTest(servico):
                leitura = prod.ler(servico, {**prod.blocos(COMPOSE, servico)[0], **prod.blocos(COMPOSE, servico)[1]})
                self.assertGreaterEqual(len(leitura.todos()), 3, sorted(leitura.todos()))
        idx = prod.ler("idx")
        self.assertLessEqual({"KAMBA_DB_NAME", "KAMBA_SECRET_DB_BATCH_PASSWORD"}, idx.exigidos)
        self.assertIn("KAMBA_SECRET_IDX_INTERNAL_TOKEN", idx.segredos)
        entrada = prod.ler("worker-canal-entrada")
        self.assertLessEqual({"KAMBA_ENTRADA_DB_URL", "KAMBA_QUEUE_URL"}, entrada.exigidos)
        self.assertIn("KAMBA_SECRET_KEK_TOKEN_CLIENTE", entrada.segredos)
        ponte = prod.ler("worker-canal-ponte-agr", prod.blocos(COMPOSE, "worker-canal-ponte-agr")[0])
        self.assertEqual(ponte.segredos, {"KAMBA_SECRET_AGR_INTERNAL_TOKEN"})

    def test_o_compose_da_o_que_cada_um_le_fora_da_lista_fechada(self):
        for servico in prod.ENTRADAS:
            with self.subTest(servico):
                self.assertEqual(prod.achados_do_servico(COMPOSE, servico), [])

    def test_cada_entrada_da_lista_ainda_e_um_achado(self):
        """Uma entrada que o compose ja resolva sai da lista, em vez de a esconder."""
        vivos = set()
        for servico in prod.ENTRADAS:
            ambiente, ficheiro = prod.blocos(COMPOSE, servico)
            leitura = prod.ler(servico, {**ambiente, **ficheiro})
            todos = prod.faltas(COMPOSE, servico, leitura.exigidos, leitura.lidos, leitura.segredos)
            vivos |= {(servico, a.split(":")[0]) for a in todos}
        self.assertEqual(set(prod.LISTA_FECHADA) - vivos, set())

    def test_a_lista_fechada_esta_no_bloco_com_o_credor(self):
        for (servico, nome), (_razao, credor) in prod.LISTA_FECHADA.items():
            with self.subTest(servico=servico, nome=nome):
                linha = next(
                    (l for l in DO_TICKET.splitlines() if f"`{servico}`" in l and f"`{nome}`" in l), None
                )
                self.assertIsNotNone(linha)
                self.assertIn(credor or "—", linha)

    def test_canario_tirar_cada_variavel(self):
        """Cada nome que o leitor ve e o bloco do servico da: tira-lo da um achado desse nome.

        Os que chegam por uma ancora (`HOST`, do `*node-env`) nao tem linha no bloco;
        o da ancora mede-se a parte.
        """
        mordidas = 0
        for servico in prod.ENTRADAS:
            ambiente, ficheiro = prod.blocos(COMPOSE, servico)
            leitura = prod.ler(servico, {**ambiente, **ficheiro})
            for nome in sorted(leitura.todos() & (set(ambiente) | set(ficheiro))):
                sem = _sem_linha(COMPOSE, servico, nome)
                if (servico, nome) in prod.LISTA_FECHADA or nome == "KAMBA_PONTE_SEGREDO" or sem is None:
                    continue
                mordidas += 1
                with self.subTest(servico=servico, nome=nome):
                    self.assertIn(f"{nome}: em falta", prod.achados_do_servico(sem, servico))
        self.assertGreaterEqual(mordidas, 100)
        sem_host = COMPOSE.replace("    HOST: 0.0.0.0\n    KAMBA_COMMIT_SHA", "    KAMBA_COMMIT_SHA", 1)
        self.assertNotEqual(sem_host, COMPOSE)
        self.assertIn("HOST: em falta", prod.achados_do_servico(sem_host, "com"))

    def test_o_leitor_le_o_que_o_compose_corre(self):
        """As `ENTRADAS` sao o `command:` de cada servico (ou o `CMD` da imagem)."""
        for servico, entrada in prod.ENTRADAS.items():
            with self.subTest(servico):
                self.assertEqual(prod.entrada_do_compose(COMPOSE, servico), entrada)
        self.assertEqual(prod.entrada_do_compose(COMPOSE, "gwy"), "services/gwy/src/server.ts")
        self.assertEqual(prod.entrada_do_compose(COMPOSE, "agr"), "kamba_agr")

    def test_canario_o_compose_corre_outro_ficheiro(self):
        trocado = COMPOSE.replace(
            'command: ["node", "services/worker-canal/src/publicador.ts"]',
            'command: ["node", "services/worker-canal/src/server.ts"]',
        )
        self.assertNotEqual(trocado, COMPOSE)
        self.assertNotEqual(
            prod.entrada_do_compose(trocado, "worker-canal-publicador"), prod.ENTRADAS["worker-canal-publicador"]
        )

    def test_canario_a_lista_nao_tapa_um_segredo_no_environment(self):
        """O nome na lista fecha a falta e a omissao, e nao um segredo no sitio errado."""
        bloco = _bloco_do_servico(COMPOSE, "com")
        linha = re.search(r"(?m)^      KAMBA_SECRET_KEK_CONTACT_DEK: .*\n", bloco)[0]
        mudado = bloco.replace(linha, "").replace("      KAMBA_ENV: prod\n", "      KAMBA_ENV: prod\n" + linha)
        self.assertNotEqual(mudado, bloco)
        self.assertEqual(
            prod.achados_do_servico(COMPOSE.replace(bloco, mudado), "com"),
            ["KAMBA_SECRET_KEK_CONTACT_DEK: segredo no `environment:`"],
        )

    def test_canario_um_obrigatorio_com_omissao(self):
        frouxo = COMPOSE.replace(
            "KAMBA_SECRET_IDX_INTERNAL_TOKEN: ${KAMBA_SECRET_IDX_INTERNAL_TOKEN:?",
            "KAMBA_SECRET_IDX_INTERNAL_TOKEN: ${KAMBA_SECRET_IDX_INTERNAL_TOKEN:-",
        )
        self.assertNotEqual(frouxo, COMPOSE)
        self.assertIn("KAMBA_SECRET_IDX_INTERNAL_TOKEN: com omissao", prod.achados_do_servico(frouxo, "idx"))

    def test_canario_uma_leitura_nova_no_codigo(self):
        publicador = (RAIZ / prod.ENTRADAS["worker-canal-publicador"]).resolve()
        texto = publicador.read_text(encoding="utf-8")
        # A referencia nova monta-se por partes: o `secrets_inventory uso` le um literal
        # numa lista `obrigatorios` como um pedido ao inventario.
        nova = "nova" + "_ref"
        for mais, nome in (
            ('exigir("KAMBA_NOVA");', "KAMBA_NOVA"),
            ('const x = process.env["KAMBA_NOVA"];', "KAMBA_NOVA"),
            ("const x = process.env.KAMBA_NOVA;", "KAMBA_NOVA"),
            ('const x = o.env["KAMBA_NOVA"];', "KAMBA_NOVA"),
            ('const x = this.env["KAMBA_NOVA"];', "KAMBA_NOVA"),
            ('const x = ambiente["KAMBA_NOVA"];', "KAMBA_NOVA"),
            ('const x = qualquer["KAMBA_NOVA"];', "KAMBA_NOVA"),
            (
                'function lerNova(env: Record<string, string>, nome: string) { return env[nome]; }\n'
                'lerNova(process.env, "KAMBA_NOVA");',
                "KAMBA_NOVA",
            ),
            ("await Secrets.arrancar({ obrigatorios: [" + f'"{nova}"' + "] });", exacto.segredo(nova)),
        ):
            with self.subTest(mais), mock.patch.dict(prod.SOBREPOR, {publicador: texto + "\n" + mais + "\n"}):
                self.assertIn(f"{nome}: em falta", prod.achados_do_servico(COMPOSE, "worker-canal-publicador"))

    def test_canario_uma_forma_que_nao_se_conhece_levanta(self):
        publicador = (RAIZ / prod.ENTRADAS["worker-canal-publicador"]).resolve()
        texto = publicador.read_text(encoding="utf-8")
        for mais in (
            "const x = process.env[variavel];", "exigir(CONSTANTE_QUE_NAO_EXISTE);",
            "await Secrets.arrancar({ obrigatorios: [config.segredo] });",
            "const { KAMBA_NOVA } = process.env;",
            "const { KAMBA_NOVA } = o.env;",
            'Object.entries(VARIAS).map(([chave, alvo]) => process.env[alvo]);',
            "function lerNova(env: Record<string, string>, alvo: string) { return env[alvo]; }",
        ):
            with self.subTest(mais), mock.patch.dict(prod.SOBREPOR, {publicador: texto + "\n" + mais + "\n"}):
                with self.assertRaises(exacto.ExigenciaPorLer):
                    prod.ler("worker-canal-publicador")
        principal = (prod.PY_CORE / "kamba_core/registo_pg/__main__.py").resolve()
        texto = principal.read_text(encoding="utf-8")
        for mais in ("os.environ.get(variavel)", "os.environ[variavel]", "_exigir(ambiente, f())"):
            with self.subTest(mais), mock.patch.dict(prod.SOBREPOR, {principal: texto + "\n" + mais + "\n"}):
                with self.assertRaises(exacto.ExigenciaPorLer):
                    prod.ler("registo-pg")

    def test_canario_uma_leitura_nova_em_python(self):
        principal = (prod.PY_CORE / "kamba_core/registo_pg/__main__.py").resolve()
        texto = principal.read_text(encoding="utf-8")
        for mais in (
            'os.environ.get("KAMBA_NOVA")', 'os.environ["KAMBA_NOVA"]', 'ambiente["KAMBA_NOVA"]',
            'amb.get("KAMBA_NOVA")', 'self.ambiente.get("KAMBA_NOVA")', 'os.environ.setdefault("KAMBA_NOVA", "")',
        ):
            with self.subTest(mais), mock.patch.dict(prod.SOBREPOR, {principal: texto + "\n" + mais + "\n"}):
                self.assertIn("KAMBA_NOVA: em falta", prod.achados_do_servico(COMPOSE, "registo-pg"))


class TestPassoDeProd(unittest.TestCase):
    """O `db/preparar_prod.py` e o passo de `staging` com o compose de `prod` (D1-A)."""

    @classmethod
    def setUpClass(cls):
        import sys

        sys.path.insert(0, str(RAIZ / "db"))
        try:
            import preparar_prod
        finally:
            sys.path.remove(str(RAIZ / "db"))
        cls.p = preparar_prod

    def test_os_passos_sao_o_papel_e_o_chatwoot_por_esta_ordem(self):
        passo = self.p.passo
        self.assertEqual(list(self.p.PASSOS.items()), [("papel", passo.papel), ("chatwoot", passo.chatwoot)])

    def test_corre_o_compose_de_prod_sem_ficheiro_de_ambiente(self):
        pilha = self.p.PilhaDeProd("kam293", {"POSTGRES_USER": "admin"})
        comando = pilha.compose("ps")
        self.assertEqual(comando[:6], ["docker", "compose", "-p", "kam293", "-f", str(self.p.COMPOSE)])
        self.assertNotIn("--env-file", comando)
        self.assertTrue(str(self.p.COMPOSE).endswith("docker-compose.prod.yml"))

    def test_so_guarda_e_esconde_os_valores_que_o_compose_le(self):
        pilha = self.p.PilhaDeProd("kam293", {
            "CHATWOOT_DB_PASSWORD": "valor-do-chatwoot-1234", "OUTRA_COISA": "valor-alheio-1234",
        })
        self.assertEqual(set(pilha.valores), {"CHATWOOT_DB_PASSWORD"})
        self.assertEqual(pilha.sem_valores("erro com valor-do-chatwoot-1234"), "erro com ***")

    def test_a_imagem_que_nao_se_constroi_e_uma_falha_com_1(self):
        with mock.patch.object(self.p.PilhaDeProd, "construir", side_effect=self.p.passo.Falha("x")):
            self.assertEqual(self.p.main(["--projecto", "kam293"], ambiente={}), 1)

    def test_o_primeiro_passo_que_falha_para_tudo(self):
        corridos = []

        def papel(_pilha):
            corridos.append("papel")
            raise self.p.passo.Falha("sem base")

        with mock.patch.object(self.p.PilhaDeProd, "construir"), \
                mock.patch.dict(self.p.PASSOS, {"papel": papel, "chatwoot": lambda _p: corridos.append("chatwoot")}):
            self.assertEqual(self.p.main(["--projecto", "kam293"], ambiente={}), 1)
        self.assertEqual(corridos, ["papel"])


class TestChatwoot(unittest.TestCase):
    PASTAS = ("/app/tmp", "/app/log", "/app/storage")

    def _tmpfs(self, compose: str, servico: str) -> dict[str, str]:
        bloco = _bloco_do_servico(compose, servico)
        return dict(re.findall(r"(?m)^      - (/app/\w+):(\S+)$", bloco))

    def test_as_pastas_sao_do_utilizador_da_imagem_com_modo_0700(self):
        for servico in ("chatwoot", "chatwoot-worker"):
            with self.subTest(servico):
                self.assertIn('user: "1001:1001"', _bloco_do_servico(COMPOSE, servico))
                pastas = self._tmpfs(COMPOSE, servico)
                self.assertEqual(set(pastas), set(self.PASTAS))
                for pasta, opcoes in pastas.items():
                    self.assertLessEqual({"uid=1001", "gid=1001", "mode=0700"}, set(opcoes.split(",")), pasta)

    def test_canario_uma_pasta_sem_dono(self):
        mudado = COMPOSE.replace("/app/log:size=64m,uid=1001,gid=1001,mode=0700", "/app/log:size=64m", 1)
        self.assertNotEqual(mudado, COMPOSE)
        self.assertEqual(self._tmpfs(mudado, "chatwoot")["/app/log"], "size=64m")


if __name__ == "__main__":
    unittest.main()
