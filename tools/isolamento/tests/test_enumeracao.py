"""A enumeracao encontra o que existe, nao inventa o que nao existe, e di-lo.

Tres grupos de afirmacoes, e o terceiro e o que faz da enumeracao um portao:

1. **encontra** — uma superficie de cada tipo, na arvore de ensaio;
2. **nao inventa** — um `Map.get("…")` nao e uma rota, e um comentario que fala
   de `new Queue(...)` nao e uma fila;
3. **nao cala** — o que nao consegue resolver entra como indeciso, e um tipo que
   fique a zero e erro e nao resultado.

O teste de meta do bloco («um tenant C novo e apanhado pela enumeracao sem
alterar o codigo da suite») tem aqui o seu equivalente no eixo que esta
enumeracao cobre: uma **superficie** nova e apanhada sem se tocar no codigo.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from isolamento import enumeracao
from isolamento.tests import apoio

#: Um corte de linha, para as arvores de ensaio que se escrevem por
#: concatenacao. Em constante porque estes ficheiros sao editados por
#: guioes, e uma sequencia de escape dentro de um literal nao sobrevive a
#: todos eles.
CORTE = chr(10)


class ComArvore(unittest.TestCase):
    def setUp(self) -> None:
        self._directorio = tempfile.TemporaryDirectory()
        self.raiz = apoio.arvore(Path(self._directorio.name))

    def tearDown(self) -> None:
        self._directorio.cleanup()

    def ids(self, itens) -> set[str]:
        return {item.id for item in itens}


class TestEncontra(ComArvore):
    def test_as_rotas_literais_e_por_constante(self) -> None:
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertIn("rota:svc:app:createApp:GET:/healthz", ids)
        self.assertIn("rota:svc:app:createApp:POST:/wa/ensaio", ids)

    def test_as_rotas_de_python(self) -> None:
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertIn("rota:pysvc:pacote/api:create_app:GET:/healthz", ids)
        self.assertIn(
            "rota:pysvc:pacote/api:create_app:POST:/internal/ensaio", ids
        )

    def test_as_tools_do_registo(self) -> None:
        self.assertEqual(
            self.ids(enumeracao.tools(self.raiz)), {"tool:tool_de_ensaio"}
        )

    def test_os_consumidores_derivam_das_subscricoes(self) -> None:
        self.assertEqual(
            self.ids(enumeracao.consumidores(self.raiz)),
            {"consumidor:agr_ensaio:ensaio.ocorreu@1"},
        )

    def test_a_fila_de_nome_literal_resolve_pelo_local(self) -> None:
        """`new Worker(fila)` com `const fila = opcoes.fila ?? FILA_DE_ENSAIO`."""
        self.assertIn("job:ensaio-inbound", self.ids(enumeracao.jobs(self.raiz)))

    def test_uma_superficie_nova_entra_sozinha(self) -> None:
        """O teste de meta: a enumeracao apanha o que ninguem lhe ensinou.

        Acrescenta-se uma rota, uma tool e uma subscricao a arvore **sem tocar
        no codigo da enumeracao**, e as tres aparecem. E a propriedade de que o
        criterio 2 depende: sem ela, a cobertura de 100% e so o espelho de uma
        lista escrita a mao.
        """
        antes = self.ids(enumeracao.enumerar(self.raiz))
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        app.write_text(
            app.read_text(encoding="utf-8").replace(
                'app.get("/healthz", (c) => c.json({}));',
                'app.get("/healthz", (c) => c.json({}));\n'
                '  app.get("/rota/nova", (c) => c.json({}));',
            ),
            encoding="utf-8",
        )
        vertical = self.raiz / "registry" / "ensaio.yaml"
        vertical.write_text(
            vertical.read_text(encoding="utf-8")
            .replace("  - tool_de_ensaio", "  - tool_de_ensaio\n  - tool_nova")
            .replace(
                "    versao: 1",
                "    versao: 1\n  - tipo: ensaio.outro\n    versao: 2",
            ),
            encoding="utf-8",
        )
        depois = self.ids(enumeracao.enumerar(self.raiz))
        self.assertEqual(
            depois - antes,
            {
                "rota:svc:app:createApp:GET:/rota/nova",
                "tool:tool_nova",
                "consumidor:agr_ensaio:ensaio.outro@2",
            },
        )


class TestNaoInventa(ComArvore):
    def test_um_map_get_nao_e_uma_rota(self) -> None:
        """`segredos.get("meta_verify_token")` nao e uma rota.

        A primeira versao da enumeracao contou seis «rotas» que eram
        `Map.get`, `Headers.get` e `segredos.get` — uma delas com o caminho
        `meta_verify_token`. Uma enumeracao que inventa superficies obriga a
        escrever casos para o que nao existe, e quem os escreve aprende a tratar
        a lista como ruido.
        """
        for item in enumeracao.rotas(self.raiz):
            self.assertNotIn("meta_verify_token", item.id)

    def test_uma_rota_comentada_nao_e_uma_rota(self) -> None:
        """O que a bateria das filas tinha e a das rotas nao tinha.

        A revisao adversarial mediu-o numa arvore de ensaio: o `_rotas_ts`
        varria a fonte **bruta** enquanto o `jobs()` lhe tirava os comentarios,
        pelo que uma rota comentada durante um *refactor* entrava na enumeracao.
        O efeito e o inverso do que o ticket fecha e custa o mesmo: o *gate*
        exige caso para uma rota que nao existe, ou a «cobertura de 100%» passa
        a contar superficies fantasma — e quem o ve aprende a tratar a lista
        como ruido.
        """
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        vivo = '  app.get("/healthz", (c) => c.json({}));'
        comentadas = (
            vivo
            + CORTE
            + '  // app.get("/morta", (c) => c.json({}));'
            + CORTE
            + '  /* app.post("/morta-em-bloco", (c) => c.json({})); */'
        )
        app.write_text(
            app.read_text(encoding="utf-8").replace(vivo, comentadas), encoding="utf-8"
        )
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertIn("rota:svc:app:createApp:GET:/healthz", ids)
        juntos = " ".join(ids)
        for fantasma in ("/morta", "/morta-em-bloco"):
            with self.subTest(fantasma=fantasma):
                self.assertNotIn(fantasma, juntos)

    def test_um_literal_com_barra_e_asterisco_nao_cega_o_resto(self) -> None:
        """O defeito que a correccao da rota comentada abriu, e que o KAM-178 mediu.

        O limpador de comentarios era uma expressao regular cega as cadeias:

        ```python
        re.sub(r"/\\*.*?\\*/", ..., fonte, flags=re.DOTALL)
        ```

        O `/*` **dentro** de `"/internal/*"` abre um comentario falso, e o
        proximo `*/` do ficheiro fecha-o: tudo entre os dois desaparece. Medido
        a 2026-11-05 no `services/com/src/api/interna.ts`, que o KAM-178
        acrescentou — o `api.use("/internal/*", ...)` engoliu o ciclo logo
        abaixo, e as **sete** rotas que ele registra ficaram invisiveis: nem
        item, nem indeciso. O criterio 2 promete 100% das rotas e o portao dava
        verde sobre 24 de 31.

        A segunda metade do mesmo defeito e o `//`: um `"https://x"` apagava o
        resto da linha, e uma rota registada depois dele na mesma linha
        desaparecia pela mesma razao.
        """
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        vivo = '  app.get("/healthz", (c) => c.json({}));'
        com_literais = (
            vivo
            + CORTE
            + '  app.use("/internal/*", async (c, next) => next());'
            + CORTE
            + '  app.get("/depois-do-asterisco", (c) => c.json({}));'
            + CORTE
            + '  /* um comentario a seguir, para fechar o falso bloco. */'
            + CORTE
            + '  const u = "https://exemplo/x"; app.get("/depois-da-barra", (c) => c.json({}));'
        )
        app.write_text(
            app.read_text(encoding="utf-8").replace(vivo, com_literais),
            encoding="utf-8",
        )
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertIn("rota:svc:app:createApp:GET:/healthz", ids)
        for sobrevivente in ("/depois-do-asterisco", "/depois-da-barra"):
            with self.subTest(rota=sobrevivente):
                self.assertIn(f"rota:svc:app:createApp:GET:{sobrevivente}", ids)

    def test_um_ciclo_sobre_uma_lista_da_um_item_por_caminho(self) -> None:
        """Sete rotas num ciclo sao sete itens, e nao um indeciso.

        E o padrao que o KAM-178 trouxe: `for (const rota of ROTAS)
        api.post(rota, ...)`. Tratar o ciclo como um indeciso nao era falso —
        um indeciso para o *gate* —, mas contava **1** superficie onde ha 7, e
        uma oitava entrada na lista nao mudava nada na enumeracao. E
        exactamente o que este ticket existe para impedir.
        """
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        vivo = '  app.get("/healthz", (c) => c.json({}));'
        com_ciclo = (
            'export const ROTAS = ["/internal/um", "/internal/dois"] as const;'
            + CORTE
            + vivo
            + CORTE
            + "  for (const rota of ROTAS) {"
            + CORTE
            + "    app.post(rota, (c) => c.json({}));"
            + CORTE
            + "  }"
        )
        app.write_text(
            app.read_text(encoding="utf-8").replace(vivo, com_ciclo), encoding="utf-8"
        )
        itens = enumeracao.rotas(self.raiz)
        ids = self.ids(itens)
        for caminho in ("/internal/um", "/internal/dois"):
            with self.subTest(caminho=caminho):
                self.assertIn(f"rota:svc:app:createApp:POST:{caminho}", ids)
        self.assertEqual(
            [item.id for item in itens if item.indeciso],
            [],
            "um ciclo resolvido nao deixa indeciso atras de si",
        )

    def test_um_ciclo_sobre_lista_com_interpolacao_fica_indeciso(self) -> None:
        """O lado seguro quando a lista nao se resolve: indeciso, nao inventado.

        Um elemento com `${...}` nao e um caminho conhecido, e devolver o texto
        cru dava um `id` com forma de rota que nunca seria atacado por ninguem.
        """
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        vivo = '  app.get("/healthz", (c) => c.json({}));'
        com_ciclo = (
            "export const ROTAS_CALCULADAS = [`/internal/${prefixo}`] as const;"
            + CORTE
            + vivo
            + CORTE
            + "  for (const rota of ROTAS_CALCULADAS) {"
            + CORTE
            + "    app.post(rota, (c) => c.json({}));"
            + CORTE
            + "  }"
        )
        app.write_text(
            app.read_text(encoding="utf-8").replace(vivo, com_ciclo), encoding="utf-8"
        )
        indecisos = [item for item in enumeracao.rotas(self.raiz) if item.indeciso]
        self.assertEqual(len(indecisos), 1, [item.id for item in indecisos])
        self.assertNotIn("${", indecisos[0].id)

    def test_duas_superficies_na_mesma_chave_sao_erro_e_nao_uma(self) -> None:
        """Um `id` repetido nao se cala: uma das duas nunca seria atacada.

        A *docstring* do `enumerar()` dizia que «a repeticao e reportada pela
        cobertura», e era falso — a `cobertura()` recebe a lista **ja
        deduplicada** e nunca ve a repeticao. A chave foi alargada duas vezes
        por esta classe de colapso (o nome da funcao, depois o modulo); o
        terceiro nivel nao tinha sentinela. Achado 17 da revisao adversarial.
        """
        app = self.raiz / "services" / "svc" / "src" / "app.ts"
        vivo = '  app.get("/healthz", (c) => c.json({}));'
        duas = vivo + CORTE + '  app.get("/healthz", (c) => c.json({ b: 1 }));'
        app.write_text(
            app.read_text(encoding="utf-8").replace(vivo, duas), encoding="utf-8"
        )
        with self.assertRaises(enumeracao.EnumeracaoInvalida) as apanhado:
            enumeracao.enumerar(self.raiz)
        self.assertIn("mesma chave", str(apanhado.exception))

    def test_um_comentario_sobre_new_queue_nao_e_uma_fila(self) -> None:
        filas = self.raiz / "packages" / "core" / "src" / "filas.ts"
        filas.write_text(
            "// Nota: o cliente tem de ir ao new Queue('nao-sou-uma-fila').\n"
            + filas.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        for item in enumeracao.jobs(self.raiz):
            self.assertNotIn("nao-sou-uma-fila", item.id)


class TestNaoCala(ComArvore):
    def test_a_fila_de_nome_calculado_fica_indecisa(self) -> None:
        indecisos = [item for item in enumeracao.jobs(self.raiz) if item.indeciso]
        self.assertTrue(
            indecisos,
            "o `new Queue(nomeCalculado())` tem de entrar como indeciso: uma "
            "enumeracao que calasse o que nao entende dava 100% pela razao errada",
        )
        self.assertTrue(all("#" in item.id for item in indecisos))

    def test_o_identificador_de_um_indeciso_nao_leva_a_linha(self) -> None:
        """Um caso registado contra `…:242` morria com um comentario a mais."""
        for item in enumeracao.jobs(self.raiz):
            if item.indeciso:
                self.assertNotRegex(item.id, r":\d+$")

    def test_um_tipo_vazio_e_erro(self) -> None:
        """O sentinela da casa: zero itens diz-se, nao passa por conforme."""
        (self.raiz / "registry" / "ensaio.yaml").unlink()
        with self.assertRaises(enumeracao.EnumeracaoInvalida) as apanhado:
            enumeracao.enumerar(self.raiz)
        self.assertIn("registry", str(apanhado.exception))

    def test_um_tipo_vazio_com_os_outros_cheios_e_erro(self) -> None:
        """A arvore le-se toda e so as filas desapareceram: quem o diz e a contagem.

        No teste de cima e a falta do `registry/` que levanta, antes de se
        contarem os tipos.
        """
        (self.raiz / "packages" / "core" / "src" / "filas.ts").write_text(
            "export const NADA = 1;\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(
            enumeracao.EnumeracaoInvalida, "nenhum item de tipo"
        ):
            enumeracao.enumerar(self.raiz)

    def test_uma_subscricao_sem_versao_e_erro(self) -> None:
        vertical = self.raiz / "registry" / "ensaio.yaml"
        vertical.write_text(
            vertical.read_text(encoding="utf-8").replace("    versao: 1", ""),
            encoding="utf-8",
        )
        with self.assertRaises(enumeracao.EnumeracaoInvalida):
            enumeracao.consumidores(self.raiz)


class TestBibliotecaPadrao(ComArvore):
    """KAM-194: as rotas de um `BaseHTTPRequestHandler`, em `libs/` tambem.

    Escreve o modulo **dentro do teste**, e nao no `apoio.arvore`, para que o
    predicado se leia aqui: a classe que estende a da biblioteca padrao, o
    `do_<VERBO>`, e a comparacao com `self.path` por literal ou constante.
    """

    MODULO = """
from http.server import BaseHTTPRequestHandler

CAMINHO = "/internal/ensaio"

def fabrica(outro):
    class Tratador(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/healthz":
                return
            if outro.path == "/nao-e-rota":
                return

        def do_POST(self):
            if self.path != CAMINHO:
                return
            if self.path == calculado():
                return

        def _ajuda(self):
            if self.path == "/escondida":
                return

    return Tratador
"""

    def escrever(self) -> None:
        alvo = self.raiz / "libs" / "py-ensaio" / "src" / "pacote" / "servidor.py"
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(self.MODULO, encoding="utf-8")

    def test_encontra_por_literal_e_por_constante(self) -> None:
        self.escrever()
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertIn("rota:py-ensaio:pacote/servidor:fabrica:GET:/healthz", ids)
        self.assertIn(
            "rota:py-ensaio:pacote/servidor:fabrica:POST:/internal/ensaio", ids
        )

    def test_nao_inventa_fora_de_do_verbo_nem_fora_de_self(self) -> None:
        self.escrever()
        ids = self.ids(enumeracao.rotas(self.raiz))
        self.assertFalse([i for i in ids if "/escondida" in i or "/nao-e-rota" in i])

    def test_o_caminho_calculado_fica_indeciso(self) -> None:
        self.escrever()
        indecisos = [
            item
            for item in enumeracao.rotas(self.raiz)
            if item.indeciso and item.id.startswith("rota:py-ensaio:")
        ]
        self.assertEqual(len(indecisos), 1, indecisos)
        self.assertIn("#", indecisos[0].id)


class TestORepositorio(unittest.TestCase):
    """A regressao: a arvore real esta conforme, e as contagens sao estas."""

    RAIZ = Path(__file__).resolve().parents[3]

    def test_as_quatro_superficies_tem_itens(self) -> None:
        agrupado = enumeracao.por_tipo(enumeracao.enumerar(self.RAIZ))
        for tipo, lista in agrupado.items():
            with self.subTest(tipo=tipo):
                self.assertTrue(lista, f"nenhum item de tipo {tipo}")

    def test_as_rotas_internas_do_agr_estao_enumeradas(self) -> None:
        ids = {item.id for item in enumeracao.rotas(self.RAIZ)}
        for caminho in (
            "/internal/turn",
            "/internal/resume",
            "/internal/event",
            "/internal/draft-decision",
            "/internal/handoff-message",
        ):
            with self.subTest(caminho=caminho):
                self.assertIn(
                    f"rota:agr:kamba_agr/api_interna:rotas:POST:{caminho}", ids
                )
        # A do classificador de screening (KAM-195) vive noutro modulo, e o
        # `Route(ROTA, ...)` le o caminho de uma constante: e o que se confere.
        self.assertIn(
            "rota:agr:kamba_agr/llm/screening:rotas:POST:/internal/screening", ids
        )

    def test_as_sete_sondas_do_worker_canal_nao_colapsam_numa(self) -> None:
        """Sete apps do mesmo servico servem `/healthz`, e sao sete itens.

        Eram cinco ate ao KAM-194, que trouxe a do `ponte.ts`, e seis ate ao
        KAM-333, que trouxe a do `hnd_servidor.ts`.

        Mediu-se: com a chave sem o modulo, as cinco colapsavam numa e
        dezassete rotas de TypeScript apareciam como doze — um caso escrito
        contra a `/healthz` de um processo dava por coberta a dos outros quatro.
        """
        ids = {item.id for item in enumeracao.rotas(self.RAIZ)}
        sondas = {
            identificador
            for identificador in ids
            if identificador.startswith("rota:worker-canal:")
            and identificador.endswith(":GET:/healthz")
        }
        self.assertEqual(len(sondas), 7, sorted(sondas))


if __name__ == "__main__":
    unittest.main()
