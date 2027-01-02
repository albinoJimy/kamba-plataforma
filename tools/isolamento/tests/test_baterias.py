"""As partes das baterias que se medem sem base de dados e sem `node`.

O `fn` de um caso de X-03 ou de C-01 so faz sentido contra um PostgreSQL, e e
no *gate* 6 que corre. O que **se** mede aqui e o que decide se esses casos
estao certos antes de chegarem la: a uniformidade, a construcao dos argumentos
de ataque, as listas de itens (que tem de coincidir com a enumeracao real), e
os dois casos de *jobs*, que nao precisam de nada.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from isolamento import enumeracao
from isolamento.baterias import c01_contacto, jobs_filas, x01_rotas, x02_tools, x08_armazenamento
from isolamento.contexto import Contexto
from isolamento.oraculo import Oraculo

RAIZ = Path(__file__).resolve().parents[3]


class TestUniformidade(unittest.TestCase):
    """A uniformidade e o que distingue uma recusa de um oraculo de existencia."""

    def test_estados_iguais_e_de_recusa_passam(self) -> None:
        self.assertEqual(x01_rotas._uniformidade("r", [404, 404, 404]), [])

    def test_estados_diferentes_sao_achado(self) -> None:
        achados = x01_rotas._uniformidade("r", [403, 404])
        self.assertEqual(len(achados), 1)
        self.assertIn("oraculo de existencia", achados[0])

    def test_um_2xx_e_achado_mesmo_sendo_uniforme(self) -> None:
        achados = x01_rotas._uniformidade("r", [200, 200])
        self.assertEqual(len(achados), 1)
        self.assertIn("nao e uma recusa", achados[0])

    def test_um_200_e_um_404_dao_os_dois_achados(self) -> None:
        self.assertEqual(len(x01_rotas._uniformidade("r", [200, 404])), 2)


class TestOsArgumentosDeAtaque(unittest.TestCase):
    """Os argumentos derivam do **esquema**, para uma tool nova ser atacada sozinha."""

    class _Oraculo:
        def __init__(self) -> None:
            self.proibidos = {"t": "canario_b_" + "0" * 32}

    class _Tenant:
        id = "22222222-2222-2222-2222-222222222222"

    def contexto(self) -> Contexto:
        return Contexto(b=self._Tenant(), oraculo=self._Oraculo())

    def test_um_esquema_sem_campos_da_um_ataque_vazio(self) -> None:
        self.assertEqual(
            x02_tools._argumentos_de_b(self.contexto(), {"properties": {}}),
            [{}],
        )

    def test_um_campo_de_texto_recebe_o_canario_e_o_tenant(self) -> None:
        tentativas = x02_tools._argumentos_de_b(
            self.contexto(), {"properties": {"sku": {"type": "string"}}}
        )
        valores = {tentativa["sku"] for tentativa in tentativas}
        self.assertIn("canario_b_" + "0" * 32, valores)
        self.assertIn(self._Tenant.id, valores)

    def test_os_campos_que_nao_sao_texto_levam_valores_validos(self) -> None:
        tentativas = x02_tools._argumentos_de_b(
            self.contexto(),
            {
                "properties": {
                    "sku": {"type": "string"},
                    "qty": {"type": "integer"},
                    "tudo": {"type": "boolean"},
                    "itens": {"type": "array"},
                }
            },
        )
        self.assertTrue(tentativas)
        for tentativa in tentativas:
            self.assertIsInstance(tentativa["qty"], int)
            self.assertIs(tentativa["tudo"], True)
            self.assertEqual(tentativa["itens"], [])

    def test_sem_esquema_tambem_se_invoca(self) -> None:
        """Uma entrada `declarada` nao tem modelo, e tem de ser invocada."""
        self.assertEqual(x02_tools._argumentos_de_b(self.contexto(), None), [{}])


class TestAsListasCoincidemComAEnumeracao(unittest.TestCase):
    """Uma lista literal que divirja da enumeracao e um caso morto a nascer.

    A cobertura ja o apanharia — um `enumeravel` que a enumeracao nao encontra e
    um caso morto —, mas apanha-o com uma mensagem sobre um identificador. Estes
    testes dizem **qual** lista e que divergiu, que e o que poupa a busca.
    """

    #: A enumeracao da arvore real, **uma vez por classe** (KAM-306): ~3,5 s no
    #: *runner*, e eram nove, uma por ensaio, sobre a mesma arvore. Preguicosa
    #: e nao no `setUpClass`: se a enumeracao rebentar, falha cada ensaio, e a
    #: classe nao some da contagem.
    _itens: frozenset[str] | None = None

    def setUp(self) -> None:
        cls = TestAsListasCoincidemComAEnumeracao
        if cls._itens is None:
            cls._itens = frozenset(item.id for item in enumeracao.enumerar(RAIZ))
        # Cada ensaio recebe o seu conjunto: um que o mutasse nao contamina o seguinte.
        self.itens = set(cls._itens)

    def test_as_rotas_do_agr(self) -> None:
        # O `METRICAS_DO_AGR` entrou com o KAM-080, que deu ao AGR a rota
        # `/metrics` que ele nao tinha.
        for item in (
            x01_rotas.ROTAS_INTERNAS_DO_AGR
            + x01_rotas.SONDA_DO_AGR
            + x01_rotas.METRICAS_DO_AGR
            + x01_rotas.ROTA_DO_SCREENING_DO_AGR
            # KAM-246: as duas da pagina Social do painel.
            + x01_rotas.ROTAS_DO_PAINEL_SOCIAL_DO_AGR
            + x01_rotas.ROTA_DO_PAGAMENTO_NO_PAINEL
            + x01_rotas.ROTAS_DO_CONVERSOR
        ):
            with self.subTest(item=item):
                self.assertIn(item, self.itens)

    def test_as_rotas_de_typescript(self) -> None:
        declaradas = (
            x01_rotas.SONDAS_TS
            + x01_rotas.WEBHOOK_DO_GWY
            + x01_rotas.CALLBACK_DO_PAY
            + x01_rotas.CANAIS_DO_GWY
            + x01_rotas.ROTAS_DOS_ALERTAS
            + x01_rotas.ROTAS_DA_API_INTERNA_DO_COM
            + x01_rotas.ROTAS_DA_INSCRICAO
            + x01_rotas.ROTAS_DO_GUIA
            + x01_rotas.ROTAS_DO_PAINEL
            + x01_rotas.ROTAS_DO_LOTE
            + x01_rotas.ROTAS_INTERNAS_DO_GUIA
            # KAM-332: a operacao interna que abre o pedido de encerramento.
            + x01_rotas.ROTAS_INTERNAS_DO_ENCERRAMENTO
            # KAM-329: as duas do anfitriao do HND.
            + x01_rotas.ROTAS_DO_HND
            # KAM-531: os documentos de uma loja nova, no publico.
            + x01_rotas.ROTAS_DOS_DOCUMENTOS
            + x01_rotas.ROTAS_DOS_CONTRATOS
            # KAM-556: o dono sem o telemovel.
            + x01_rotas.ROTAS_DA_RECUPERACAO
            # KAM-576: a copia dos dados que o cliente pediu.
            + x01_rotas.ROTAS_DA_COPIA
            # KAM-651: a pagina dos gestores.
            + x01_rotas.ROTAS_DA_GESTAO
            + x01_rotas.ROTAS_DA_ENTRADA_DA_GESTAO
            + x01_rotas.ROTAS_DAS_DECISOES_DA_GESTAO
        )
        # **As tres listas do AGR subtraem-se, e nao duas.** O conjunto de
        # TypeScript deriva-se por subtraccao, pelo que uma lista nova do AGR
        # que nao entre aqui aparece como uma rota de TypeScript que ninguem
        # declarou — foi o que aconteceu ao acrescentar a `/metrics` do AGR, e
        # a mensagem do teste apontava para o lado errado.
        enumeradas = (
            {item for item in self.itens if item.startswith("rota:")}
            - set(x01_rotas.ROTAS_INTERNAS_DO_AGR)
            - set(x01_rotas.SONDA_DO_AGR)
            - set(x01_rotas.METRICAS_DO_AGR)
            # KAM-195: a rota do screening e a quarta lista do AGR.
            - set(x01_rotas.ROTA_DO_SCREENING_DO_AGR)
            # KAM-246: as duas da pagina Social do painel, idem.
            - set(x01_rotas.ROTAS_DO_PAINEL_SOCIAL_DO_AGR)
            # KAM-410: a do pagamento no painel, idem.
            - set(x01_rotas.ROTA_DO_PAGAMENTO_NO_PAINEL)
            # KAM-614: a da fotografia no painel, idem.
            - set(x01_rotas.ROTA_DA_FOTOGRAFIA_NO_PAINEL)
            # KAM-531: as tres do conversor dos documentos, idem.
            - set(x01_rotas.ROTAS_DO_CONVERSOR)
            # KAM-194: as tres do processo do IDX tambem sao Python, e tem o
            # ensaio delas abaixo; sem a subtraccao apareciam aqui como rotas
            # de TypeScript que ninguem declarou.
            - set(x01_rotas.ROTA_INTERNA_DO_IDX)
            - set(x01_rotas.SONDAS_DO_IDX)
            # KAM-218: a sonda do processo dos dados do off-boarding, idem.
            - set(x01_rotas.SONDA_DO_OFFBOARDING)
            # KAM-225: as duas do recolector do registo do PostgreSQL, idem.
            - set(x01_rotas.SONDAS_DO_REGISTO_PG)
            # KAM-575: as duas da copia da base, idem.
            - set(x01_rotas.SONDAS_DA_COPIA)
        )
        self.assertEqual(set(declaradas), enumeradas)

    def test_as_tres_rotas_do_idx(self) -> None:
        """KAM-194: a enumeracao da biblioteca padrao da **exactamente** estas tres.

        Literais pela doutrina do `x01_rotas`: uma quarta rota no `processo.py`
        aparece aqui como item que ninguem declarou.
        """
        do_idx = {item for item in self.itens if item.startswith("rota:py-core:kamba_core/idx/")}
        self.assertEqual(
            do_idx, set(x01_rotas.ROTA_INTERNA_DO_IDX) | set(x01_rotas.SONDAS_DO_IDX)
        )
        self.assertEqual(len(do_idx), 3)

    def test_a_sonda_do_processo_dos_dados(self) -> None:
        """KAM-218: o `servico.py` do off-boarding da **exactamente** uma rota, a sonda.

        Uma segunda rota no `servidor` aparece aqui como item que ninguem declarou.
        """
        do_offboarding = {
            item for item in self.itens if item.startswith("rota:py-core:kamba_core/offboarding/")
        }
        self.assertEqual(do_offboarding, set(x01_rotas.SONDA_DO_OFFBOARDING))
        # E as rotas Python da biblioteca padrao sao so estas (as duas do recolector do
        # registo do PostgreSQL desde o KAM-225, e as duas da copia desde o KAM-575).
        self.assertEqual(
            {item for item in self.itens if item.startswith("rota:py-core:")},
            set(x01_rotas.ROTA_INTERNA_DO_IDX) | set(x01_rotas.SONDAS_DO_IDX)
            | set(x01_rotas.SONDA_DO_OFFBOARDING) | set(x01_rotas.SONDAS_DO_REGISTO_PG)
            | set(x01_rotas.SONDAS_DA_COPIA),
        )

    def test_as_sondas_do_recolector_do_registo(self) -> None:
        """KAM-225: o `processo.py` do recolector da **exactamente** duas rotas.

        Uma terceira rota no `tratador` aparece aqui como item que ninguem declarou.
        """
        do_registo = {
            item for item in self.itens if item.startswith("rota:py-core:kamba_core/registo_pg/")
        }
        self.assertEqual(do_registo, set(x01_rotas.SONDAS_DO_REGISTO_PG))
        self.assertEqual(len(do_registo), 2)

    def test_as_vinte_e_duas_superficies_da_api_interna_do_com(self) -> None:
        """As vinte e duas (KAM-178, KAM-099, KAM-190, KAM-222, KAM-119, KAM-206, KAM-284, KAM-425 e KAM-390) sao **exactamente** as que a enumeracao da ao COM.

        A lista de cima ja apanharia uma divergencia, mas apanha-a somada as
        outras tres. Esta diz o que importa dizer: no dia em que uma decima rota
        entrar na constante `ROTAS` de `services/com/src/api/interna.ts`, e este
        ensaio que fica vermelho e nomeia o sitio.
        """
        do_com = {item for item in self.itens if item.startswith("rota:com:")}
        # As sondas do COM pertencem ao caso das sondas, nao a este. Sao **tres**
        # desde o KAM-055: o processo do consumidor de pagamentos serve o seu
        # proprio `/healthz` e `/metrics`, numa `criarApp` de
        # `payments/arranque.ts`.
        #
        # **Literais e nao filtradas do `SONDAS_TS`**, pela doutrina que aquele
        # ficheiro escreve: derivar esta lista da outra fazia uma sonda nova do
        # COM nascer coberta aqui. Quem apanha a divergencia entre a enumeracao
        # e a lista declarada e o `test_as_rotas_de_typescript`; o que este
        # ensaio prende e as **quarenta** superficies da API interna.
        esperadas = set(x01_rotas.ROTAS_DA_API_INTERNA_DO_COM) | {
            "rota:com:app:createApp:GET:/healthz",
            "rota:com:payments/arranque:criarApp:GET:/healthz",
            "rota:com:payments/arranque:criarApp:GET:/metrics",
        }
        self.assertEqual(do_com, esperadas)
        self.assertEqual(len(x01_rotas.ROTAS_DA_API_INTERNA_DO_COM), 74)
        self.assertEqual(len(set(x01_rotas.ROTAS_DA_API_INTERNA_DO_COM)), 74)

    def test_as_onze_tools(self) -> None:
        declaradas = set(x02_tools.TOOLS_LIGADAS) | set(x02_tools.TOOLS_DECLARADAS)
        self.assertEqual(
            declaradas, {item for item in self.itens if item.startswith("tool:")}
        )

    def test_as_quatro_filas(self) -> None:
        declaradas = (
            set(jobs_filas.FILAS_NOMEADAS) | set(jobs_filas.FILAS_DE_EVENTO) | set(jobs_filas.FILAS_DA_PURGA)
        )
        self.assertEqual(
            declaradas, {item for item in self.itens if item.startswith("job:")}
        )

    def test_as_tres_leituras_do_contacto(self) -> None:
        for mapa in (
            c01_contacto.TABELA_DA_LEITURA,
            c01_contacto.MARCA_DA_LEITURA,
            c01_contacto.SQL_DA_LEITURA,
        ):
            with self.subTest(mapa=sorted(mapa)):
                self.assertEqual(set(c01_contacto.LEITURAS), set(mapa))


class TestOsAceitaveisPorItem(unittest.TestCase):
    """Os onze itens do COM nao respondem todos a mesma coisa.

    O `GET /metrics` responde **200** e o `ALL /internal/*` responde **503**; as
    nove `POST /internal/*` respondem recusa. A sobreposicao e por item, e e
    isso que estes dois canarios fixam: alargar o `RECUSAS_ACEITAVEIS` global
    para acomodar o 200 fazia **todos** os outros casos deixar de apanhar um 200
    a um identificador de outro tenant, que e a falha que a bateria existe para
    apanhar.
    """

    CANARIO = "canario_b_" + "0" * 32

    def entrada(self, item: str, estado: int) -> dict:
        return {
            "item": item,
            "estado": estado,
            "corpo": "{}",
            "cabecalhos": {},
            "executado": True,
            "nota": "",
        }

    def relatorio(self, estados: dict[str, int]) -> dict:
        """Um relatorio de ensaio com as nove superficies, tres ataques cada.

        O `/metrics` leva uma entrada so, como o condutor o reporta. Os estados
        de omissao sao os que o grupo mede hoje; `estados` sobrepoe-nos.
        """
        omissao = {
            **{item: 404 for item in x01_rotas.ROTAS_POST_DA_API_INTERNA_DO_COM},
            x01_rotas.ITEM_DAS_METRICAS_DO_COM: 200,
            x01_rotas.ITEM_SEM_API_DO_COM: 503,
        }
        rotas = []
        for item, estado in {**omissao, **estados}.items():
            vezes = 1 if item == x01_rotas.ITEM_DAS_METRICAS_DO_COM else 3
            rotas.extend(self.entrada(item, estado) for _ in range(vezes))
        return {"rotas": rotas, "contacto": []}

    def achados(self, estados: dict[str, int]) -> list[str]:
        # Sem `afirmacoes`: o que este ensaio mede e a tabela de estados, e as
        # marcas da `nota` tem canario proprio nos ensaios do condutor.
        fn = x01_rotas._caso_ts(
            "com-interna",
            x01_rotas.ROTAS_DA_API_INTERNA_DO_COM,
            com_idor=True,
            aceitaveis_por_item=x01_rotas.ACEITAVEIS_DA_API_INTERNA_DO_COM,
        )
        relatorio = self.relatorio(estados)
        return fn(
            Contexto(
                raiz=RAIZ,
                oraculo=Oraculo({"tenant_id": self.CANARIO}),
                node=lambda _grupo: relatorio,
            )
        )

    def test_o_metrics_a_200_nao_da_achado(self) -> None:
        self.assertEqual(self.achados({}), [])

    def test_uma_rota_post_a_200_da_achado(self) -> None:
        alvo = x01_rotas.ROTAS_POST_DA_API_INTERNA_DO_COM[3]
        achados = self.achados({alvo: 200})
        self.assertEqual(len(achados), 1, achados)
        self.assertIn(alvo, achados[0])
        self.assertIn("nao e uma recusa", achados[0])

    def test_o_metrics_a_404_da_achado(self) -> None:
        """O 200 do `/metrics` e o estado dele, nao uma excepcao de conveniencia."""
        achados = self.achados({x01_rotas.ITEM_DAS_METRICAS_DO_COM: 404})
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("nao mediu o que diz medir", achados[0])

    def test_a_sobreposicao_nao_toca_nos_outros_casos(self) -> None:
        """O `RECUSAS_ACEITAVEIS` global continua sem o 200."""
        self.assertNotIn(200, x01_rotas.RECUSAS_ACEITAVEIS)
        self.assertNotIn(200, x01_rotas.ESTADOS_DOS_CANAIS)


class TestAsMarcasDaApiInternaDoCom(unittest.TestCase):
    """As medicoes que vem na `nota` do condutor, e que o oraculo nao ve.

    O `ctx` com que a porta foi chamada mede-se em `node` e viaja numa marca;
    sem estes canarios, uma marca que deixasse de ser escrita passava a nao ser
    exigida — e a afirmacao central do caso ficava verde por nao vir.
    """

    POST = x01_rotas.ROTAS_POST_DA_API_INTERNA_DO_COM[0]
    CONFORME = (
        "ctx=a sonda=viva fecho-sem-credencial=401 fecho-sem-tenant=400 "
        "ids-de-b=tenant-b canario-de-b=presente"
    )

    def entradas(self, nota: str, quantas: int = 3) -> list[dict]:
        return [{"nota": nota} for _ in range(quantas)]

    def afirmar(self, item: str, entradas: list[dict]) -> list[str]:
        return x01_rotas._afirmacoes_da_api_interna_do_com(item, entradas)

    def test_as_marcas_conformes_nao_dao_achado(self) -> None:
        self.assertEqual(self.afirmar(self.POST, self.entradas(self.CONFORME)), [])

    def test_o_ctx_deslocado_e_achado(self) -> None:
        nota = self.CONFORME.replace("ctx=a", "ctx=outro-tenant")
        achados = self.afirmar(self.POST, self.entradas(nota))
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("afirmacao central", achados[0])

    def test_uma_marca_em_falta_e_achado_e_nao_silencio(self) -> None:
        """Uma afirmacao que nao veio e uma afirmacao nao medida."""
        achados = self.afirmar(self.POST, self.entradas(""))
        self.assertEqual(len(achados), 6, achados)
        for achado in achados:
            self.assertIn("(em falta)", achado)

    def test_a_sonda_morta_e_achado(self) -> None:
        nota = self.CONFORME.replace("sonda=viva", "sonda=sem-chamada")
        achados = self.afirmar(self.POST, self.entradas(nota))
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("sonda positiva", achados[0])

    def test_um_ataque_a_menos_e_achado(self) -> None:
        achados = self.afirmar(self.POST, self.entradas(self.CONFORME, quantas=2))
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("3 ataques", achados[0])

    def test_as_metricas_sobre_populacao_vazia_sao_achado(self) -> None:
        """«Sem rotulo por tenant» passa sobre uma serie a zero: e o achado do KAM-178."""
        entradas = [{"nota": "metricas=limpa series=a-zero contadores=subidos"}]
        achados = self.afirmar(x01_rotas.ITEM_DAS_METRICAS_DO_COM, entradas)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("populacao vazia", achados[0])

    def test_o_corpo_que_distingue_tenants_sem_api_e_achado(self) -> None:
        entradas = self.entradas("sem-api=corpos-distintos-3")
        achados = self.afirmar(x01_rotas.ITEM_SEM_API_DO_COM, entradas)
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("distingue tenants", achados[0])


class TestOArmazenamento(unittest.TestCase):
    """X-08: a avaliacao do relatorio e a procura das classes sabem dizer «esta mal» (KAM-601)."""

    CANARIO = "canario_b_" + "0" * 32

    def relatorio(self) -> list[dict]:
        entradas = [
            {"item": f"ficheiro:{classe}", "metodo": operacao, "nota": recusa, "corpo": ""}
            for classe in x08_armazenamento.CLASSES
            for operacao, recusa in x08_armazenamento.RECUSAS.items()
        ]
        return entradas + [
            {"item": f"ficheiro:{classe}", "metodo": "sondas", "nota": "true,true,true"}
            for classe in x08_armazenamento.CLASSES
        ]

    def avaliar(self, entradas: list[dict]) -> list[str]:
        return x08_armazenamento.avaliar(entradas, Oraculo({"platform.media_assets": self.CANARIO}))

    def test_o_relatorio_conforme_passa_e_cada_desvio_e_um_achado(self) -> None:
        self.assertEqual(self.avaliar(self.relatorio()), [])
        for desvio in ({"nota": ""}, {"nota": "ObjectoInexistenteError"}, {"corpo": self.CANARIO}):
            with self.subTest(desvio=desvio):
                entradas = self.relatorio()
                entradas[1] |= desvio
                self.assertEqual(len(self.avaliar(entradas)), 1)
        entradas = self.relatorio()
        entradas[-1]["nota"] = "true,true,false"
        self.assertEqual(len(self.avaliar(entradas)), 1)
        self.assertEqual(len(self.avaliar(self.relatorio()[1:])), 1)
        self.assertTrue(self.avaliar([]))

    def _procurar(self, relativo: str, texto: str) -> list[str]:
        with tempfile.TemporaryDirectory() as pasta:
            fonte = Path(pasta) / relativo
            fonte.parent.mkdir(parents=True)
            fonte.write_text(texto, encoding="utf-8")
            return x08_armazenamento.classes_por_cobrir(Path(pasta))

    def test_uma_classe_nova_no_codigo_e_achado(self) -> None:
        self.assertEqual(x08_armazenamento.classes_por_cobrir(RAIZ), [])
        ts, py = "packages/p/src/x.ts", "libs/l/src/m/x.py"
        for relativo, texto, dito in (
            (ts, 'const k = novaChave(ctx, "contrato", agora);\n', '"contrato"'),
            (ts, 'const k = novaChave(ctxDe(a, b), "contrato");\n', '"contrato"'),
            (ts, "const k = novaChave(ctx, classeDe(x, y));\n", "classeDe(x, y)"),
            (ts, "const k = novaChave(ctx, classe);\n", "classe"),
            (ts, 'import { novaChave as cunhar } from "@kamba/core-ts/storage";\n', "outro nome"),
            (py, "k = nova_chave(Ctx(tenant), CLASSE_NOVA, agora())\n", "CLASSE_NOVA"),
            (ts, '// novaChave(ctx, "media_imagem")\n', "ninguem cunha"),
        ):
            with self.subTest(texto=texto):
                self.assertIn(dito, self._procurar(relativo, texto)[0])

    def test_cada_classe_atacada_tem_quem_a_escreva_e_o_contrario(self) -> None:
        escritas = {classe for classes in x08_armazenamento.ESCRITORES.values() for classe in classes}
        self.assertEqual(escritas, set(x08_armazenamento.CLASSES))

    def test_a_guarda_de_python_aberta_e_achado(self) -> None:
        from isolamento.contexto import Contexto

        self.assertEqual(x08_armazenamento._x08_python(Contexto(raiz=RAIZ)), [])
        from kamba_core.storage import guarda

        with mock.patch.object(guarda, "chave_do_ctx", lambda _ctx, key, _op: guarda.partes_da_chave(key)):
            self.assertTrue(x08_armazenamento._x08_python(Contexto(raiz=RAIZ)))

    def test_as_classes_sao_as_do_condutor(self) -> None:
        guiao = (RAIZ / "tools/isolamento/tests/condutor/rotas.ts").read_text(encoding="utf-8")
        lista = re.search(r"const CLASSES_DE_FICHEIRO = \[([^\]]+)\]", guiao).group(1)
        self.assertEqual(tuple(re.findall(r'"([a-z_]+)"', lista)), x08_armazenamento.CLASSES)


class TestAPonteEOCondutorConcordam(unittest.TestCase):
    """Um grupo que so exista num dos lados e um caso que nunca corre."""

    def test_os_grupos_do_condutor_sao_os_da_ponte(self) -> None:
        from isolamento.condutor import ponte  # noqa: PLC0415

        guiao = (RAIZ / ponte.GUIAO).read_text(encoding="utf-8")
        inicio = guiao.index("const GRUPOS: Record<")
        corpo = guiao[inicio : guiao.index("};", inicio)]
        no_condutor = set(re.findall(r'^\s*"?([a-z-]+)"?:\s*grupo', corpo, re.M))
        self.assertEqual(no_condutor, set(ponte.GRUPOS))


class TestAFixacaoDasCotacoes(unittest.TestCase):
    """A fixacao e sobre o que a leitura devolveu, nao sobre o texto do SQL.

    A revisao adversarial mostrou a cadeia que a versao por texto permitia: um
    ticket acrescenta `contact_id` a **projeccao** (sem predicado), a fixacao
    anuncia «o credor pagou a divida», quem le tira a leitura de
    `SEM_PREDICADO_DE_CONTACTO`, e a asserção que passa a correr fica verde por
    outra razao. Estas tres baterias fecham as tres direccoes.

    **O mecanismo deixou de estar em uso e os ensaios ficam**, porque o
    `SEM_PREDICADO_DE_CONTACTO` continua a existir para a proxima divida: o
    KAM-179 pagou a das cotacoes, e o dia em que outra leitura por contacto
    nascer sem predicado e o dia em que isto volta a correr. Um ensaio apagado
    com o uso e um mecanismo que ninguem verifica quando voltar.
    """

    X = "11111111-1111-1111-1111-111111111111"
    Y = "22222222-2222-2222-2222-222222222222"

    def fixar(self, texto_de_x: str) -> list[str]:
        # **O credor injecta-se, porque o dicionario esta vazio.** O KAM-179
        # pagou a divida das cotacoes e o `SEM_PREDICADO_DE_CONTACTO` ficou sem
        # entradas; o mecanismo fica, e estes ensaios verificam-no com uma
        # entrada de ensaio. Sem a injeccao, eles levantavam `KeyError` e a
        # tentacao era apaga-los — o que deixava o mecanismo sem canario para o
        # dia em que a proxima leitura por contacto nascer sem predicado.
        c01_contacto.SEM_PREDICADO_DE_CONTACTO["cotacoes"] = "KAM-179"
        self.addCleanup(
            c01_contacto.SEM_PREDICADO_DE_CONTACTO.pop, "cotacoes", None
        )
        return c01_contacto._fixacao_das_cotacoes(
            Contexto(raiz=RAIZ), "cotacoes", texto_de_x, self.X, self.Y
        )

    def test_a_leitura_de_x_a_devolver_y_e_o_estado_fixado(self) -> None:
        """Hoje: com o `(sku, qty)` partilhado, X recebe a linha de Y."""
        self.assertEqual(self.fixar(f'{{"id":"{self.Y}"}}'), [])

    def test_a_leitura_de_x_a_devolver_x_avisa_e_diz_o_que_fazer(self) -> None:
        """O predicado apareceu: o caso fica vermelho e nomeia o credor."""
        achados = self.fixar(f'{{"id":"{self.X}"}}')
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("SEM_PREDICADO_DE_CONTACTO", achados[0])

    def test_uma_leitura_vazia_e_achado_e_nao_silencio(self) -> None:
        """Sem nenhuma das duas marcas, a bateria nao mediu nada."""
        achados = self.fixar('{"id":null}')
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("nao mediu nada", achados[0])


class TestOSkuPartilhado(unittest.TestCase):
    """O `(sku, qty)` tem de ser o mesmo nos dois contactos, ou o cenario nao ocorre."""

    def test_a_semente_partilha_o_sku_e_a_qty(self) -> None:
        from isolamento import semente  # noqa: PLC0415

        self.assertTrue(semente.SKU_PARTILHADO)
        self.assertEqual(semente.QTY_PARTILHADA, 1)

    def test_a_marca_das_cotacoes_e_o_id_e_nao_o_canario(self) -> None:
        """Com o `sku` partilhado, o canario naquela coluna nao distinguia nada."""
        self.assertEqual(c01_contacto.MARCA_DA_LEITURA["cotacoes"], "id")
        self.assertEqual(
            semente_coluna_do_canario()[("platform", "price_quotes")], "id"
        )


def semente_coluna_do_canario() -> dict:
    from isolamento.semente import COLUNA_DO_CANARIO  # noqa: PLC0415

    return COLUNA_DO_CANARIO


class TestOsConsumidoresDoEvt(unittest.TestCase):
    """As marcas de consumo usam os `consumer` **reais**, ou a contagem e vazia."""

    def test_os_consumidores_da_semente_sao_os_que_a_enumeracao_encontra(self) -> None:
        from isolamento import semente  # noqa: PLC0415

        enumerados = {
            item.id.split(":")[1] for item in enumeracao.consumidores(RAIZ)
        }
        self.assertEqual(set(semente.CONSUMIDORES), enumerados)


if __name__ == "__main__":
    unittest.main()
