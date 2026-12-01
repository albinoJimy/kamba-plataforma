"""Deteccao de segredo pedido pelo codigo e ausente do inventario (KAM-010).

Esta e a ferramenta do criterio de aceitacao «uma verificacao de CI falha se o
codigo pedir um segredo ausente do inventario». O repositorio da verde no alvo
`uso` desde o KAM-269, e essa execucao faz-se **por comando**: nenhum ensaio daqui
le a arvore real, porque a suite corre no *gate* 4 e isso ligava o alvo a um
*gate*, que e decisao do fundador. A prova de que a ferramenta morde sao estes
casos, e os canarios do fim correm a linha de comandos sobre arvores temporarias
com o inventario real.
"""

from __future__ import annotations

import contextlib
import io
import shutil
import tempfile
import unittest
import warnings
from pathlib import Path

from secrets_inventory.cli import main
from secrets_inventory.inventario import CAMINHO_INVENTARIO, Inventario, Segredo
from secrets_inventory.uso import analisar_texto, ficheiros, verificar


def segredo(
    identificador: str, instancias: str = "nenhuma", consumidores: tuple[str, ...] = ("GWY",)
) -> Segredo:
    return Segredo(
        id=identificador,
        fonte_08_5="Meta App Secret",
        owner="eng_canais",
        rotacao_dias=182,
        rotacao_gatilho="incidente",
        ambientes=("dev", "prod"),
        obrigatorio_em=("prod",),
        consumidores=consumidores,
        instancias=instancias,
        anel=False,
        kid=False,
    )


def inventario(*segredos: Segredo, raizes: tuple[str, ...] = ("services",)) -> Inventario:
    return Inventario(
        segredos=segredos, raizes=raizes, excluir=(), estado="proposta"
    )


class TestDeteccao(unittest.TestCase):
    def test_pedido_literal_por_receptor_conhecido(self) -> None:
        for linha in (
            'const v = await secrets.get("meta_app_secret");',
            "valor = segredos.get('meta_app_secret')",
            'const v = cofre.get("meta_app_secret")',
            "v = secret_provider.get('meta_app_secret')",
        ):
            with self.subTest(linha=linha):
                achados, problemas = analisar_texto("a.ts", linha)
                self.assertEqual([a.referencia for a in achados], ["meta_app_secret"])
                self.assertEqual(problemas, [])

    def test_pedido_literal_por_metodo_proprio_da_porta(self) -> None:
        for linha in (
            'await qualquerCoisa.getRing("meta_app_secret")',
            "provider.get_ring('meta_app_secret')",
            'await p.versions("meta_app_secret")',
        ):
            with self.subTest(linha=linha):
                achados, _ = analisar_texto("a.ts", linha)
                self.assertEqual([a.referencia for a in achados], ["meta_app_secret"])

    def test_get_de_dicionario_nao_e_um_pedido(self) -> None:
        # A primeira versao deste verificador marcou 27 acessos a dicionario do
        # `tools/` como segredos em falta. Um verificador que grita em acessos a
        # dicionario e um verificador que alguem desliga.
        for linha in (
            'versao = dados.get("version")',
            'if manifesto.get("dependencies"):',
            'cfg.get("types", [])',
        ):
            with self.subTest(linha=linha):
                achados, problemas = analisar_texto("a.py", linha)
                self.assertEqual(achados, [])
                self.assertEqual(problemas, [])

    def test_variavel_de_ambiente(self) -> None:
        achados, _ = analisar_texto(
            "docker-compose.yml", "      - KAMBA_SECRET_META_APP_SECRET=${X}"
        )
        self.assertEqual([a.referencia for a in achados], ["meta_app_secret"])
        self.assertEqual(achados[0].origem, "variavel")

    def test_variavel_de_ambiente_com_instancia(self) -> None:
        achados, _ = analisar_texto(
            "a.env", "KAMBA_SECRET_META_CLIENT_TOKEN__7f3cAb=valor"
        )
        self.assertEqual([a.referencia for a in achados], ["meta_client_token/7f3cAb"])
        self.assertEqual(achados[0].familia, "meta_client_token")

    def test_o_sufixo_do_anel_nao_e_uma_familia_nova(self) -> None:
        # `..._ANTERIOR` e a segunda posicao do anel do mesmo segredo. Sem este
        # corte, todo o `.env` com um anel definido falharia a verificacao com um
        # nome que o inventario nunca vai ter.
        achados, _ = analisar_texto(
            ".env.example", "KAMBA_SECRET_META_APP_SECRET_ANTERIOR=x"
        )
        self.assertEqual([a.familia for a in achados], ["meta_app_secret"])

    def test_lista_de_obrigatorios(self) -> None:
        for texto in (
            'obrigatorios: ["meta_app_secret", "meta_verify_token"],',
            "obrigatorios=['meta_app_secret', 'meta_verify_token'],",
            'obrigatorios: [\n  "meta_app_secret",\n  "meta_verify_token",\n]',
        ):
            with self.subTest(texto=texto):
                achados, _ = analisar_texto("a.ts", texto)
                self.assertEqual(
                    sorted(a.referencia for a in achados),
                    ["meta_app_secret", "meta_verify_token"],
                )
                self.assertTrue(all(a.origem == "obrigatorios" for a in achados))

    def test_pedido_dinamico_sem_marca_e_um_problema(self) -> None:
        achados, problemas = analisar_texto("a.ts", "await secrets.get(nome);")
        self.assertEqual(achados, [])
        self.assertEqual(len(problemas), 1)
        self.assertIn("nome dinamico", problemas[0])
        self.assertIn("a.ts:1", problemas[0])

    def test_pedido_dinamico_com_marca_e_razao_passa(self) -> None:
        achados, problemas = analisar_texto(
            "a.ts",
            "await secrets.get(ref);  // kamba:secrets-inventory dinamico "
            "ref vem de tenant_channels.token_ref (KAM-003)",
        )
        self.assertEqual(achados, [])
        self.assertEqual(problemas, [])

    def test_marca_sem_razao_nao_conta(self) -> None:
        # Uma linha por forma de comentario da arvore. O fecho do comentario, a
        # pontuacao e o codigo a seguir ao fecho nao sao razao.
        marca = "kamba:secrets-inventory dinamico"
        for linha in (
            f"secrets.get(ref);  // {marca}",
            f"secrets.get(ref);  // {marca}   ",
            f"secrets.get(ref);  // {marca} --",
            f"secrets.get(ref)  # {marca}",
            f"secrets.get(ref)  # {marca} 123",
            f"secrets.get(ref)  # {marca}  # noqa: E501",
            f"secrets.get(ref);  // {marca} // eslint-disable-line",
            f"secrets.get(ref);  // {marca} /* eslint-disable-line */",
            f"secrets.get(ref)  # {marca}.x",
            f"secrets.get(ref)  # {marca}-mente por uma razao",
            f"secrets.get(ref) * {marca} uma razao",
            f"secrets.get(ref) <!-- {marca} --> uma razao",
            f"secrets.get(ref);  /* {marca} */",
            f"secrets.get(ref);  /* {marca} */ outra(coisa);",
            f"  /* {marca} */ secrets.get(ref);",
            f" * {marca} */ secrets.get(ref);",
            f"secrets.get(ref) <!-- {marca} -->",
        ):
            with self.subTest(linha=linha):
                _, problemas = analisar_texto("a.ts", linha)
                self.assertEqual(len(problemas), 1)

    def test_marca_com_razao_passa_em_cada_forma_de_comentario(self) -> None:
        marca = "kamba:secrets-inventory dinamico a constante REF e a dona do nome"
        for linha in (
            f"secrets.get(ref);  // {marca}",
            f"secrets.get(ref)  # {marca}",
            f"secrets.get(ref);  /* {marca} */",
            f"secrets.get(ref);  /** {marca} */",
            f"secrets.get(ref)  #: {marca}",
            f"x = 'it\\'s'; secrets.get(ref);  // {marca}",
            f'x = "a"; secrets.get(ref);  // {marca}',
            f" * secrets.get(ref) // {marca}",
            f" * {marca}: secrets.get(ref)",
            f"secrets.get(ref) <!-- {marca} -->",
        ):
            with self.subTest(linha=linha):
                self.assertEqual(analisar_texto("a.ts", linha)[1], [])

    def test_marca_fora_de_um_comentario_nao_conta(self) -> None:
        marca = "kamba:secrets-inventory dinamico uma razao"
        for cadeia in (
            f'"{marca}"',
            f'"// {marca}"',
            f"'# {marca}'",
            f"`/* {marca} */`",
            f'"a\\"// {marca}"',
        ):
            with self.subTest(cadeia=cadeia):
                _, problemas = analisar_texto("a.ts", f"f(secrets.get(ref), {cadeia});")
                self.assertEqual(len(problemas), 1)

    def test_cada_pedido_da_linha_e_verificado(self) -> None:
        # Um literal na mesma linha escondia o dinamico ao lado.
        for linha in (
            'f(secrets.get("meta_app_secret"), secrets.get(nome));',
            'f(secrets.get(nome), secrets.get("meta_app_secret"));',
            'f(await p.getRing("meta_app_secret"), await p.versions(nome));',
        ):
            with self.subTest(linha=linha):
                achados, problemas = analisar_texto("a.ts", linha)
                self.assertEqual([a.referencia for a in achados], ["meta_app_secret"])
                self.assertEqual(len(problemas), 1)
        achados, problemas = analisar_texto(
            "a.ts", 'f(secrets.get("um_segredo",), cofre.get( "outro_segredo" ));'
        )
        self.assertEqual([a.referencia for a in achados], ["um_segredo", "outro_segredo"])
        self.assertEqual(problemas, [])

    def test_uma_chamada_sem_argumentos_nao_esconde_o_dinamico_ao_lado(self) -> None:
        _, problemas = analisar_texto("a.ts", "f(secrets.get(nome), pacote.versions());")
        self.assertEqual(len(problemas), 1)

    def test_um_literal_com_mais_alguma_coisa_e_dinamico(self) -> None:
        for linha in (
            'secrets.get("meta_" + nome)',
            'secrets.getRing("meta_app_secret", opcoes)',
            "secrets.get(`meta_client_token/${tenant}`)",
            "secrets.get(",
        ):
            with self.subTest(linha=linha):
                achados, problemas = analisar_texto("a.ts", linha)
                self.assertEqual(achados, [])
                self.assertEqual(len(problemas), 1)

    def test_uma_chamada_sem_argumentos_nao_e_um_pedido(self) -> None:
        self.assertEqual(analisar_texto("a.ts", "pacote.versions()"), ([], []))

    def test_um_nome_que_acaba_como_um_receptor_nao_e_o_cofre(self) -> None:
        self.assertEqual(analisar_texto("a.ts", 'meucofre.get("uma_chave")'), ([], []))

    def test_declarado_ou_lido_inteiro_nao_e_um_prefixo(self) -> None:
        # Uma variavel sem instancia e um nome que nenhum leitor procura.
        nome = "KAMBA_SECRET_LLM_PROVIDER_KEY__"
        for caminho, linha in (
            ("a.yml", f"      {nome}: x"),
            ("a.yml", f"      X: ${{{nome}:?do cofre}}"),
            ("a.yml", f'      - "{nome}" + x'),
            ("a.env", f"{nome}=valor"),
            (".env.example", f"{nome}="),
            ("Dockerfile", f"ENV {nome}=x"),
            ("a.py", f'os.environ["{nome}"]'),
            ("a.py", f'{{"{nome}": "x"}}'),
            ("a.ts", f"process.env.{nome}"),
            ("a.ts", f"process.env.{nome} + x"),
        ):
            with self.subTest(caminho=caminho, linha=linha):
                achados, _ = analisar_texto(caminho, linha)
                self.assertEqual({a.familia for a in achados}, {"llm_provider_key__"})

    def test_o_prefixo_com_a_instancia_por_juntar(self) -> None:
        for linha in (
            '"KAMBA_SECRET_LITELLM_VIRTUAL_KEY__" + tenant',
            'f"KAMBA_SECRET_LITELLM_VIRTUAL_KEY__{tenant}"',
            "`KAMBA_SECRET_LITELLM_VIRTUAL_KEY__<uuid>`",
            "`KAMBA_SECRET_LITELLM_VIRTUAL_KEY__${tenant}`",
        ):
            with self.subTest(linha=linha):
                achados, _ = analisar_texto("a.py", linha)
                self.assertEqual([a.familia for a in achados], ["litellm_virtual_key"])
                self.assertEqual([a.referencia for a in achados], ["litellm_virtual_key/"])


class TestObrigatorios(unittest.TestCase):
    """O mesmo nome de campo em dois sitios: o arranque da porta, e o contrato."""

    CONTRATO = (
        "export const CATALOGO = {\n"
        '  "agent.replied": {\n'
        "    versoes: [1, 2],\n"
        '    obrigatorios: ["canal", "contact_id"],\n'
        '    permitidos: ["canal", "contact_id"],\n'
        "  },\n"
    )

    def test_o_contrato_de_evento_nao_conta(self) -> None:
        self.assertEqual(analisar_texto("eventos.ts", self.CONTRATO), ([], []))

    def test_o_arranque_da_porta_conta(self) -> None:
        for caminho, texto in (
            ("a.ts", 'Secrets.arrancar({ servico, provider, obrigatorios: ["chave_nova"] });'),
            (
                "a.ts",
                "Secrets.arrancar({\n  servico,\n  obrigatorios: [\n"
                '    "chave_nova",\n  ],\n  aviso,\n});',
            ),
            ("a.py", 'Secrets.arrancar(servico="agr", provider=p, obrigatorios=["chave_nova"])'),
            ("a.py", "Secrets(\n    servico='x',\n    obrigatorios=[\n        'chave_nova',\n    ],\n)"),
        ):
            with self.subTest(texto=texto):
                achados, _ = analisar_texto(caminho, texto)
                self.assertEqual([a.referencia for a in achados], ["chave_nova"])

    def test_e_a_forma_que_decide_e_nao_o_ficheiro(self) -> None:
        # Um arranque escrito no ficheiro gerado contava, e um dos dois campos
        # vizinhos sozinho nao faz de um arranque um contrato.
        arranque = 'Secrets.arrancar({ obrigatorios: ["chave_nova"] });\n'
        achados, _ = analisar_texto(
            "packages/contracts/src/eventos.gerado.ts", self.CONTRATO + "};\n" + arranque
        )
        self.assertEqual([a.referencia for a in achados], ["chave_nova"])
        for texto in (
            '{ obrigatorios: ["chave_nova"], permitidos: ["chave_nova"] }',
            '{ versoes: [1], obrigatorios: ["chave_nova"], aviso }',
            # Os dois vizinhos, mas longe da lista.
            '{ versoes: [1], outro, obrigatorios: ["chave_nova"], permitidos: ["a"] }',
            '{ versoes: [1], obrigatorios: ["chave_nova"], outro, permitidos: ["a"] }',
            # E o que so se parece com eles.
            '{ versoes: [], obrigatorios: ["chave_nova"], permitidos: ["a"] }',
            '{ versoes: ["um"], obrigatorios: ["chave_nova"], permitidos: ["a"] }',
            '{ outrasversoes: [1], obrigatorios: ["chave_nova"], permitidos: ["a"] }',
            '{ versoes: [1], obrigatorios: ["chave_nova"], permitidos }',
        ):
            with self.subTest(texto=texto):
                achados, _ = analisar_texto("a.ts", texto)
                self.assertEqual([a.referencia for a in achados], ["chave_nova"])


class TestDicionarioComNomeDeCofre(unittest.TestCase):
    """`segredos = bruto.get("segredos") or {}` faz de `segredos` um dicionario."""

    LIGACAO = '    segredos = bruto.get("segredos") or {}\n'
    USO = '    x = segredos.get("chave_nova")\n'

    def _pedidos(self, texto: str, caminho: str = "a.py") -> int:
        achados, problemas = analisar_texto(caminho, texto)
        return len(achados) + len(problemas)

    def test_a_seccao_de_um_dicionario_nao_e_o_cofre(self) -> None:
        for corpo in (
            self.LIGACAO + self.USO,
            self.LIGACAO + '\n    if a:\n        f(segredos.get("a_um"), segredos.get(nome))\n',
            self.LIGACAO + '    f(\n        f"{segredos.get(\'a_um\')!r}"\n    )\n',
            self.LIGACAO + '    def g():\n        return segredos.get("a_um")\n',
            "    for b in c:\n    " + self.LIGACAO + "    " + self.USO,
        ):
            with self.subTest(corpo=corpo):
                self.assertEqual(self._pedidos("def f(bruto):\n" + corpo), 0)
                self.assertEqual(self._pedidos("async def f(bruto):\n" + corpo), 0)

    def test_tudo_o_resto_continua_a_contar(self) -> None:
        f = "def f(bruto):\n"
        ligacao, uso = self.LIGACAO, self.USO
        casos = {
            "sem ligacao": "def f(segredos):\n" + uso,
            "outra funcao": f + ligacao + "def g():\n" + uso,
            "parametro de outra": f + ligacao + "def g(segredos):\n" + uso,
            "antes da ligacao": f + uso + ligacao,
            "segunda atribuicao": f + ligacao + "    segredos = porta\n" + uso,
            "atribuicao abaixo": f + ligacao + uso + "    segredos = porta\n",
            "parametro com o mesmo nome": "def f(bruto, segredos):\n" + ligacao + uso,
            "import com o mesmo nome": f + ligacao + "    import a as segredos\n" + uso,
            "import de um submodulo": f + ligacao + "    import segredos.x\n" + uso,
            "global": f + "    global segredos\n" + ligacao + uso,
            "except com o mesmo nome": f
            + ligacao
            + "    try:\n        pass\n    except E as segredos:\n        pass\n"
            + uso,
            "funcao com o mesmo nome": f + ligacao + "    def segredos(): ...\n" + uso,
            "ciclo com o mesmo nome": f + ligacao + "    for segredos in c:\n    " + uso,
            "ligado numa funcao de dentro": "def f(b):\n    def g(b):\n    "
            + ligacao
            + "        return 1\n"
            + uso,
            "ligado numa classe de dentro": "def f(b):\n    class A:\n    "
            + ligacao
            + "        y = 1\n"
            + uso,
            "nome do modulo": ligacao.strip() + "\ndef g():\n" + uso,
            "nome da classe": "class A:\n" + ligacao + "    def g(self):\n    " + uso,
            "docstring com a ligacao": '"""\n' + ligacao + '"""\ndef g():\n' + uso,
            "sem o dicionario vazio": 'def f(b):\n    segredos = b.get("s")\n' + uso,
            "com outra omissao": 'def f(b):\n    segredos = b.get("s") or c\n' + uso,
            "com um dicionario cheio": 'def f(b):\n    segredos = b.get("s") or {1: c}\n' + uso,
            "com tres alternativas": 'def f(b):\n    segredos = b.get("s") or c or {}\n' + uso,
            "com and": 'def f(b):\n    segredos = b.get("s") and {}\n' + uso,
            "outro metodo": 'def f(b):\n    segredos = b.abrir("s") or {}\n' + uso,
            "dois alvos": 'def f(b):\n    segredos = c = b.get("s") or {}\n' + uso,
            "atributo": f + ligacao + '    x = self.segredos.get("chave_nova")\n',
            "outro receptor": f + ligacao + '    x = cofre.get("chave_nova")\n',
            "lambda que o tapa": f + ligacao + "    g = lambda segredos: 1\n" + uso,
            "modulo que nao se le": f + ligacao + uso + "def (\n",
        }
        for origem in ("porta", "provider", "o_provedor", "cofre_das_chaves", "Secrets"):
            casos[f"tirada de {origem}"] = (
                f'def f({origem}):\n    segredos = {origem}.get("s") or {{}}\n' + uso
            )
        for nome, texto in casos.items():
            with self.subTest(caso=nome):
                self.assertEqual(self._pedidos(texto), 1)

    def test_um_escape_antigo_nao_e_um_aviso_da_ferramenta(self) -> None:
        texto = "X = 'a" + chr(92) + "_b'\ndef f(bruto):\n" + self.LIGACAO + self.USO
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            self.assertEqual(self._pedidos(texto), 0)

    def test_so_em_python(self) -> None:
        texto = "def f(bruto):\n" + self.LIGACAO + self.USO
        self.assertEqual(self._pedidos(texto, "a.ts"), 1)


class TestVerificacaoContraOInventario(unittest.TestCase):
    def _verificar(self, nome: str, conteudo: str, inv: Inventario) -> list[str]:
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            alvo = raiz / "services" / "gwy" / nome
            alvo.parent.mkdir(parents=True)
            alvo.write_text(conteudo, encoding="utf-8")
            _, erros = verificar(raiz, inv)
            return erros

    def test_segredo_no_inventario_passa(self) -> None:
        erros = self._verificar(
            "server.ts",
            'const v = await secrets.get("meta_app_secret");',
            inventario(segredo("meta_app_secret")),
        )
        self.assertEqual(erros, [])

    def test_segredo_ausente_do_inventario_falha(self) -> None:
        erros = self._verificar(
            "server.ts",
            'const v = await secrets.get("chave_inventada");',
            inventario(segredo("meta_app_secret")),
        )
        self.assertEqual(len(erros), 1)
        self.assertIn("'chave_inventada'", erros[0])
        self.assertIn("ops/secrets-inventory.yaml", erros[0])

    def test_familia_sem_instancias_pedida_com_instancia_falha(self) -> None:
        erros = self._verificar(
            "server.ts",
            'await secrets.get("meta_app_secret/abc");',
            inventario(segredo("meta_app_secret", instancias="nenhuma")),
        )
        self.assertEqual(len(erros), 1)
        self.assertIn("instancias: nenhuma", erros[0])

    def test_familia_com_instancias_pedida_sem_instancia_falha(self) -> None:
        # Pedir a familia devolveria o segredo de nenhum dos tenants.
        erros = self._verificar(
            "server.ts",
            'await secrets.get("meta_client_token");',
            inventario(segredo("meta_client_token", instancias="tenant")),
        )
        self.assertEqual(len(erros), 1)
        self.assertIn("instancias: tenant", erros[0])

    def test_o_prefixo_confere_a_familia(self) -> None:
        # Cortar o `__` sem mais trocava um erro por outro: a familia tem
        # instancias, e o prefixo so serve para lhas juntar.
        linha = 'v = "KAMBA_SECRET_LITELLM_VIRTUAL_KEY__" + tenant'
        self.assertEqual(
            self._verificar(
                "a.py", linha, inventario(segredo("litellm_virtual_key", instancias="tenant"))
            ),
            [],
        )
        erros = self._verificar("a.py", linha, inventario(segredo("litellm_virtual_key")))
        self.assertEqual(len(erros), 1)
        self.assertIn("instancias: nenhuma", erros[0])
        erros = self._verificar("a.py", linha, inventario(segredo("outra_chave")))
        self.assertEqual(len(erros), 1)
        self.assertIn("litellm_virtual_key", erros[0])

    def test_variavel_de_ambiente_ausente_do_inventario_falha(self) -> None:
        erros = self._verificar(
            "docker-compose.yml",
            "environment:\n  - KAMBA_SECRET_CHAVE_INVENTADA=x\n",
            inventario(segredo("meta_app_secret")),
        )
        self.assertEqual(len(erros), 1)
        self.assertIn("chave_inventada", erros[0])


class TestSelecaoDeFicheiros(unittest.TestCase):
    def test_uma_raiz_pode_ser_um_ficheiro(self) -> None:
        # O `.env.example` esta na raiz do repositorio, e declarar `.` como raiz
        # para o apanhar varreria o repositorio inteiro.
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            (raiz / ".env.example").write_text(
                "KAMBA_SECRET_META_APP_SECRET=x\n", encoding="utf-8"
            )
            inv = Inventario(
                segredos=(segredo("meta_app_secret"),),
                raizes=(".env.example",),
                excluir=(),
                estado="proposta",
            )
            escolhidos = [c.name for c in ficheiros(raiz, inv)]
            self.assertEqual(escolhidos, [".env.example"])
            achados, erros = verificar(raiz, inv)
            self.assertEqual(erros, [])
            self.assertEqual([a.referencia for a in achados], ["meta_app_secret"])


    def test_respeita_raizes_e_excepcoes_e_poda_node_modules(self) -> None:
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            for relativo in (
                "services/gwy/src/server.ts",
                "services/gwy/tests/server.test.ts",
                "services/gwy/node_modules/x/index.js",
                "services/gwy/dist/server.js",
                "docs/nota.md",
                "packages/core-ts/src/a.ts",
            ):
                alvo = raiz / relativo
                alvo.parent.mkdir(parents=True, exist_ok=True)
                alvo.write_text("// vazio\n", encoding="utf-8")

            inv = Inventario(
                segredos=(),
                raizes=("services", "packages"),
                excluir=("services/gwy/tests",),
                estado="proposta",
            )
            escolhidos = [c.relative_to(raiz).as_posix() for c in ficheiros(raiz, inv)]
            # A ordem segue `analise_raizes`, nao o alfabeto: ler o inventario
            # de cima para baixo e o que torna a saida reproduzivel.
            self.assertEqual(
                escolhidos, ["services/gwy/src/server.ts", "packages/core-ts/src/a.ts"]
            )


class TestCanarios(unittest.TestCase):
    """O alvo `uso`, pela linha de comandos, com o inventario real.

    A arvore e temporaria e so tem o ficheiro com o defeito: a arvore real mede-se
    por comando (ver o cabecalho).
    """

    RAIZ = Path(__file__).resolve().parents[3]

    def _correr(self, caminho: str, conteudo: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            for relativo in (CAMINHO_INVENTARIO, Path("docs/tecnica/00_Arquitectura_Solucao.md")):
                destino = raiz / relativo
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.RAIZ / relativo, destino)
            alvo = raiz / caminho
            alvo.parent.mkdir(parents=True, exist_ok=True)
            alvo.write_text(conteudo, encoding="utf-8")
            erros = io.StringIO()
            with contextlib.redirect_stderr(erros), contextlib.redirect_stdout(io.StringIO()):
                codigo = main(["--root", str(raiz), "uso"])
            return codigo, erros.getvalue()

    def test_sem_defeito_da_verde(self) -> None:
        codigo, erros = self._correr(
            "services/gwy/src/canario.ts",
            'const a = await secrets.get("meta_app_secret");\n'
            'Secrets.arrancar({ obrigatorios: ["meta_verify_token"] });\n',
        )
        self.assertEqual((codigo, erros), (0, ""))

    def test_cada_defeito_da_um_com_o_ficheiro_e_a_linha(self) -> None:
        for caminho, conteudo, esperado in (
            (
                "services/gwy/src/canario.ts",
                '// um\nawait secrets.get("chave_inventada");\n',
                ":2: o codigo pede o segredo 'chave_inventada'",
            ),
            (
                "libs/py-core/src/canario.py",
                "# um\n# dois\nsegredos.get(nome)\n",
                ":3: pedido de segredo com nome dinamico",
            ),
            (
                "infra/compose/canario.yml",
                "environment:\n  - KAMBA_SECRET_CHAVE_INVENTADA=x\n",
                ":2: o codigo pede o segredo 'chave_inventada'",
            ),
            (
                "packages/contracts/src/eventos.gerado.ts",
                '// um\nSecrets.arrancar({ obrigatorios: ["chave_inventada"] });\n',
                ":2: o codigo pede o segredo 'chave_inventada'",
            ),
            (
                "services/agr/src/canario.py",
                'Secrets.arrancar(servico="agr", obrigatorios=["chave_inventada"])\n',
                ":1: o codigo pede o segredo 'chave_inventada'",
            ),
        ):
            with self.subTest(caminho=caminho):
                codigo, erros = self._correr(caminho, conteudo)
                self.assertEqual(codigo, 1)
                self.assertEqual(erros.count("ERRO"), 1)
                self.assertIn(caminho + esperado, erros)


if __name__ == "__main__":
    unittest.main()
