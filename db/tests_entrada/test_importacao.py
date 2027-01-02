"""A importacao por CSV e o stock do dono, com o servidor de producao do COM (KAM-390).

Corre o `services/com/src/server.ts` contra o PostgreSQL do *gate*, sem codigo de
ensaio no meio: o que aqui se mede e o que so o motor da. A tranca da importacao, o
indice parcial que deixa entrar uma por loja, os privilegios da `0108` ao `kamba_app`,
o `CHECK` do reservado contra uma reserva a serio e a retoma de um processo morto com
`SIGKILL` a meio do ficheiro.

As regras linha a linha estao em `services/com/tests/produtos.importacao.test.ts`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import ComBase, ConsultaDoTypeScript
from tests_entrada import node
from tests_entrada.test_entrada import ARRANQUE, _sonda, esperar_por, porta_livre

CREDENCIAL_DO_COM = f"ensaio-com-{secrets.token_hex(8)}"
SEGREDO_DE_INTENTS = f"v1:{base64.b64encode(secrets.token_bytes(32)).decode()}"
ACABAR = 90.0
PUBLICAR_TS = Path(__file__).resolve().parents[2] / "services" / "com" / "src" / "releitura" / "publicar.ts"
ACTIVACAO_TS = Path(__file__).resolve().parents[2] / "packages" / "core-ts" / "src" / "activacao" / "sql.ts"

CSV = (
    "sku;nome;categoria;preco_tipo;preco_kz;stock\r\n"
    "ARR-5;Arroz 5 kg;mercearia;fixo;12 500;40\r\n"
    "OLE-1;Óleo 1 L;mercearia;fixo;2300;0\r\n"
    "MAU-1;Com virgula;mercearia;fixo;12,50;1\r\n"
)


class TestImportacao(ComBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.processos: list = []
        cls.addClassCleanup(lambda: [p.parar() for p in cls.processos if p.vivo()])
        cls.admin = ligacao.ligar("admin")
        cls.admin.autocommit = True
        cls.addClassCleanup(cls.admin.close)
        cls.com = cls.lancar_com()

    @classmethod
    def lancar_com(cls):
        porta = porta_livre()
        com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                "KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO_DE_INTENTS,
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL_DO_COM,
                "COM_RESERVA_NA_CRIACAO": "1",
                "COM_STOCK_DO_DONO": "1",
                "COM_CODIGO_DE_BARRAS": "1",
                "KAMBA_ENV": "dev",
                "PORT": str(porta),
                "HOST": "127.0.0.1",
            },
            "com-importacao",
            porta=porta,
        )
        cls.processos.append(com)
        if not esperar_por(lambda: _sonda(porta), ARRANQUE):
            raise AssertionError(f"o com nao comecou a responder{com.diagnostico()}")
        return com

    def setUp(self) -> None:
        super().setUp()
        self.cursor = self.admin.cursor()
        self.tenant = self.loja()

    def loja(self) -> str:
        tenant = factories.tenant(self.cursor)
        factories.entitlement(self.cursor, tenant, modulo="pagamentos", limites={"manual_max_minor": 10**9})
        factories.confianca(self.cursor, tenant, tecto=10**9)
        return tenant

    # ---------------------------------------------------------------- o COM

    def chamar(self, rota: str, corpo: dict, *, tenant: str | None = None, actor: str = "dono", com=None):
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{(com or self.com).porta}/internal/{rota}",
            data=json.dumps({**corpo, "actor": {"kind": actor, "id": "dono-390"}, "trace_id": uuid.uuid4().hex}).encode(),
            method="POST",
            headers={
                "content-type": "application/json",
                "x-kamba-interno": CREDENCIAL_DO_COM,
                "x-kamba-tenant": tenant or self.tenant,
            },
        )
        try:
            with urllib.request.urlopen(pedido, timeout=30) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            return erro.code, json.loads(erro.read() or b"{}")

    def importar(
        self, csv: str, *, repetir: bool = False, confirmar: bool = False, publicar: bool = False, tenant=None, com=None
    ) -> dict:
        codigo, resposta = self.chamar(
            "import-catalog",
            {
                "conteudo_base64": base64.b64encode(csv.encode()).decode(),
                "preco_maximo_minor": "10000000000",
                "publicar": publicar,
                "confirmar_variacao": confirmar,
                "repetir": repetir,
            },
            tenant=tenant,
            com=com,
        )
        self.assertEqual(codigo, 200, f"{resposta}{(com or self.com).diagnostico()}")
        return resposta["valor"]

    def estado(self, *, tenant=None, com=None) -> dict | None:
        codigo, resposta = self.chamar("get-import", {}, tenant=tenant, com=com)
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]

    def acabada(self, **onde) -> dict:
        self.assertTrue(
            esperar_por(lambda: (self.estado(**onde) or {}).get("estado") == "concluida", ACABAR),
            f"{self.estado(**onde)}{self.com.diagnostico()}",
        )
        return self.estado(**onde)

    # -------------------------------------------------------------- leituras

    def catalogo(self, tenant: str | None = None) -> list[tuple]:
        self.cursor.execute(
            "SELECT sku, nome, categoria, preco_tipo, preco_minor, stock_quantidade, stock_reservada, estado "
            "  FROM platform.offer_terms WHERE tenant_id = %s ORDER BY sku",
            (tenant or self.tenant,),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def produtos_da_activacao(self) -> list[tuple]:
        """O que a activacao ve do catalogo: a posicao 4 e o estado, a 7 a categoria e a 8 a confirmacao do dono."""
        q = ConsultaDoTypeScript("SQL_PRODUTOS", ACTIVACAO_TS)
        ligacao_da_app = ligacao.ligar("app")
        try:
            cursor = ligacao_da_app.cursor()
            factories.contexto(cursor, self.tenant)
            cursor.execute(q.sql, q.args(self.tenant))
            return [tuple(linha) for linha in cursor.fetchall()]
        finally:
            ligacao_da_app.close()

    def faltas(self) -> dict:
        """`sku` → o que o painel diz que falta e porque o nome nao passa, iguais na lista e no produto."""
        itens = self.chamar("list-offers", {})[1]["valor"]["itens"]
        for o in itens:
            uma = self.chamar("get-offer", {"sku": o["sku"]})[1]["valor"]
            self.assertEqual(uma.get("faltaParaVender"), o.get("faltaParaVender"))
        return {o["sku"]: (o.get("faltaParaVender"), o.get("nomePorAprovar")) for o in itens}

    def contar(self, tabela: str, filtro: str = "true") -> int:
        self.cursor.execute(f"SELECT count(*) FROM platform.{tabela} WHERE tenant_id = %s AND {filtro}", (self.tenant,))
        return int(self.cursor.fetchone()[0])

    def vender(self, sku: str, qty: int) -> tuple[int, dict]:
        """Uma encomenda a serio, pelo caminho do agente. Devolve a resposta do `create-order`."""
        rascunho = {
            "contact_id": factories.contacto(self.cursor, self.tenant), "draft_id": f"d-{uuid.uuid4().hex[:12]}",
            "draft_version": 1, "entrega_modo": "levantamento", "linhas": [{"sku": sku, "qty": qty}],
        }
        codigo, proposta = self.chamar("propose-cart", rascunho, actor="agente")
        self.assertEqual(codigo, 200, proposta)
        return self.chamar(
            "create-order",
            {**rascunho, "cart_id": proposta["valor"]["cart_id"], "total_esperado_minor": proposta["valor"]["total_minor"]},
            actor="agente",
        )

    def a_venda(self, sku: str) -> None:
        # O screening nao e o que esta suite mede: publica-se como o dono da tabela.
        self.cursor.execute(
            "UPDATE platform.offer_terms SET estado = 'publicado' WHERE tenant_id = %s AND sku = %s", (self.tenant, sku)
        )

    # --------------------------------------------------------------- ensaios

    def test_o_ficheiro_entra_e_repetido_da_o_mesmo_catalogo(self) -> None:
        self.assertEqual(self.importar(CSV)["resultado"], "aceite")
        fim = self.acabada()
        self.assertEqual((fim["linhas"], fim["criadas"], fim["porPublicar"]), (3, 2, 2), fim)
        self.assertEqual(fim["recusadas"], [{"numero": 4, "sku": "MAU-1", "motivo": "preco_invalido"}])
        catalogo = self.catalogo()
        self.assertEqual(
            catalogo,
            [
                ("ARR-5", "Arroz 5 kg", "mercearia", "fixo", 1_250_000, 40, 0, "rascunho"),
                ("OLE-1", "Óleo 1 L", "mercearia", "fixo", 230_000, 0, 0, "rascunho"),
            ],
        )
        self.assertEqual(self.contar("audit_log", "action = 'stock.adjust'"), 2)
        self.assertEqual(self.contar("audit_log", "action = 'price.update'"), 2)
        self.assertEqual(self.contar("catalog_imports", "linhas IS NOT NULL"), 0)

        auditorias, eventos = self.contar("audit_log"), self.contar("events_outbox")
        self.assertEqual(self.importar(CSV)["resultado"], "repetida")
        self.assertEqual(self.contar("catalog_imports"), 1)
        self.assertEqual(self.importar(CSV, repetir=True)["resultado"], "aceite")
        self.assertEqual(self.acabada()["iguais"], 2)
        self.assertEqual(self.catalogo(), catalogo)
        self.assertEqual((self.contar("audit_log"), self.contar("events_outbox")), (auditorias, eventos))

    def test_uma_reserva_activa_nao_se_atropela_e_esgotado_ouve_se(self) -> None:
        self.importar(CSV)
        self.acabada()
        self.a_venda("ARR-5")
        codigo, criada = self.vender("ARR-5", 3)
        self.assertEqual(codigo, 200, criada)

        # Pelo ficheiro.
        self.importar("sku;stock\nARR-5;2\n")
        self.assertEqual(
            self.acabada()["recusadas"], [{"numero": 2, "sku": "ARR-5", "motivo": "abaixo_do_reservado", "minimo": 3}]
        )
        # E pelo painel, sem deixar gravado o preco que vinha com ele.
        oferta = self.chamar("get-offer", {"sku": "ARR-5"})[1]["valor"]
        pedido = {"sku": "ARR-5", "preco_tipo": "fixo", "preco_minor": "1300000", "versao": oferta["versao"]}
        self.assertEqual(self.chamar("update-offer", {**pedido, "stock": 2})[0], 400)
        self.assertEqual(self.catalogo()[0][4:7], (1_250_000, 40, 3))

        # No reservado aceita-se: nao sobra nenhuma, e o cliente ouve «sem stock».
        codigo, gravada = self.chamar("update-offer", {**pedido, "stock": 3})
        self.assertEqual((codigo, gravada["valor"]["stockQuantidade"]), (200, 3), gravada)
        vista = self.chamar("offer-view", {"sku": "ARR-5"}, actor="agente")[1]["valor"]
        self.assertEqual(vista["disponibilidade"], "sem stock", vista)
        codigo, recusada = self.vender("ARR-5", 1)
        self.assertEqual((codigo, recusada["erro"]), (409, "OUT_OF_STOCK"))

    def test_sem_classificador_o_produto_fica_por_ler_e_a_releitura_sabe_que_o_dono_o_mandou_por_a_venda(self) -> None:
        """KAM-500. Este COM nao tem `KAMBA_AGR_URL`: as regras deixam passar, e ninguem le o nome."""
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "  versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, 'categoria', 'moda', 'permitida', '{}', '1.0.0+m.2', 'regra', sha256('moda'))",
            (self.tenant,),
        )
        csv = (
            "sku;nome;categoria;preco_tipo;preco_kz;stock\n"
            "CAM-1;Camisola de malha;moda;fixo;9000;4\nVIN-1;Vinho tinto;moda;fixo;9000;4\n"
        )
        self.importar(csv, publicar=True)
        self.assertEqual(self.acabada()["porPublicar"], 2)

        def do_painel() -> dict:
            codigo, lista = self.chamar("list-offers", {})
            self.assertEqual(codigo, 200, lista)
            for o in lista["valor"]["itens"]:
                uma = self.chamar("get-offer", {"sku": o["sku"]})[1]["valor"]
                self.assertEqual(uma.get("nomePorAprovar"), o.get("nomePorAprovar"))
            return {o["sku"]: (o["estado"], o.get("nomePorAprovar")) for o in lista["valor"]["itens"]}

        self.assertEqual(do_painel(), {"CAM-1": ("rascunho", "por_ler"), "VIN-1": ("rascunho", "bloqueada")})

        # A releitura le o nome e aprova-o: a partir dai o pedido do dono encontra-se, com quem o fez.
        def pedidos() -> list[tuple]:
            q = ConsultaDoTypeScript("SQL_PEDIDOS_JA_LIDOS", PUBLICAR_TS)
            self.cursor.execute(q.sql, q.args(self.tenant))
            return [tuple(linha)[:2] for linha in self.cursor.fetchall()]

        self.assertEqual(pedidos(), [])
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "  versao_politica, origem, conteudo_sha256) "
            "SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', '{moda}', versao_politica, 'llm', conteudo_sha256 "
            "  FROM platform.screening_decision WHERE tenant_id = %s AND sujeito_ref = 'CAM-1' LIMIT 1",
            (self.tenant,),
        )
        self.assertEqual(pedidos(), [("CAM-1", "dono-390")])

    def test_o_que_o_ficheiro_publica_conta_para_activar_a_loja(self) -> None:
        """KAM-549. O catalogo minimo le-se com o SQL da activacao, como `kamba_app`, sobre o que o COM deixou."""
        nomes = {f"CAM-{i}": f"Camisola de malha {i}" for i in range(1, 6)}
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "  versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, 'categoria', 'moda', 'permitida', '{}', '1.0.0+m.2', 'regra', sha256('moda'))",
            (self.tenant,),
        )
        linhas = "".join(f"{sku};{nome};moda;fixo;9000;4\n" for sku, nome in nomes.items())
        folha = "sku;nome;categoria;preco_tipo;preco_kz;stock\n" + linhas
        # Sem classificador os nomes ficam por ler: a leitura deles escreve-se aqui, e o dono volta a mandar publicar.
        self.importar(folha, publicar=True)
        self.assertEqual(self.acabada()["porPublicar"], 5)
        self.assertEqual({(l[1], l[4]) for l in self.produtos_da_activacao()}, {(sku, "rascunho") for sku in nomes})
        # O painel diz o que falta: a categoria a quem nao a tem, e por agora so o nome a estes.
        self.importar("sku;nome;preco_tipo;preco_kz\nSEM-1;Sem categoria;fixo;100\n")
        self.acabada()
        self.assertEqual(self.faltas(), {**{sku: (None, "por_ler") for sku in nomes}, "SEM-1": ("sem_categoria", None)})
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "  versao_politica, origem, conteudo_sha256) "
            "SELECT DISTINCT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', '{moda}'::text[], versao_politica, 'llm', "
            "       conteudo_sha256 FROM platform.screening_decision WHERE tenant_id = %s AND sujeito_tipo = 'produto'",
            (self.tenant,),
        )
        self.assertEqual(self.faltas()["CAM-1"], ("por_publicar", None))
        self.importar(folha, publicar=True, repetir=True)
        self.assertEqual(self.acabada()["porPublicar"], 0)
        self.assertEqual(self.faltas(), {**{sku: (None, None) for sku in nomes}, "SEM-1": ("sem_categoria", None)})
        # KAM-643: o que o dono retirou nao volta com o ficheiro, mas volta no painel.
        self.assertEqual(self.chamar("set-product-on-sale", {"sku": "CAM-1", "a_venda": False})[0], 200)
        self.importar(folha, publicar=True, repetir=True)
        self.assertEqual(self.acabada()["porPublicar"], 1)
        self.assertEqual(self.faltas()["CAM-1"], ("retirado", None))
        self.assertEqual(self.chamar("set-product-on-sale", {"sku": "CAM-1", "a_venda": True})[1]["valor"], {"estado": "publicado"})
        self.assertEqual(self.faltas()["CAM-1"], (None, None))
        self.cursor.execute("DELETE FROM platform.offer_terms WHERE tenant_id = %s AND sku = 'SEM-1'", (self.tenant,))

        self.assertEqual(self.contar("catalog_ingestions"), 0)
        self.assertEqual(
            [(l[1], l[4], l[7], l[8]) for l in self.produtos_da_activacao()],
            [(sku, "publicado", "moda", True) for sku in nomes],
        )

    def test_duas_ao_mesmo_tempo_entra_uma(self) -> None:
        linhas = "".join(f"P-{i};Produto {i};fixo;100;1\n" for i in range(300))
        ficheiros = [f"sku;nome;preco_tipo;preco_kz;stock\n{linhas}F-{n};Fim;fixo;1;1\n" for n in range(4)]
        respostas: list[dict] = []
        fios = [threading.Thread(target=lambda f=f: respostas.append(self.importar(f))) for f in ficheiros]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join()
        self.assertEqual(sorted(r["resultado"] for r in respostas), ["aceite", "em_curso", "em_curso", "em_curso"])
        self.assertEqual(self.acabada()["criadas"], 301)
        self.assertEqual(self.contar("catalog_imports"), 1)

    def test_o_processo_morre_a_meio_e_outro_retoma_da_ultima_linha(self) -> None:
        total = 1_500
        csv = "sku;nome;preco_tipo;preco_kz;stock\n" + "".join(
            f"P-{i:04};Produto {i};fixo;{100 + i};{i % 7}\n" for i in range(total)
        )
        vitima = self.lancar_com()
        self.importar(csv, com=vitima)
        self.assertTrue(esperar_por(lambda: self.contar("offer_terms") > 50, ACABAR, 0.01))
        if vitima.contentor is not None:
            subprocess.run(["docker", "kill", vitima.contentor], capture_output=True, check=False)
        else:
            vitima.popen.kill()
        vitima.popen.wait(timeout=60)

        self.cursor.execute(
            "SELECT proxima, estado FROM platform.catalog_imports WHERE tenant_id = %s", (self.tenant,)
        )
        marca, estado = self.cursor.fetchone()
        self.assertEqual(estado, "em_curso")
        self.assertLess(marca, total, "o ficheiro acabou antes de o processo morrer: o ensaio nao mediu nada")
        # A marca e as linhas sao a mesma transaccao: nem uma a mais, nem uma a menos.
        self.assertEqual(self.contar("offer_terms", "stock_quantidade IS NOT NULL"), marca)
        self.assertEqual(self.contar("audit_log"), 2 * marca)

        # Ainda nao passaram os 30 s: ler o estado nao a retoma.
        self.assertEqual(self.estado()["tratadas"], marca)
        self.cursor.execute(
            "UPDATE platform.catalog_imports SET atualizado_at = now() - interval '1 minute' WHERE tenant_id = %s",
            (self.tenant,),
        )
        fim = self.acabada()
        self.assertEqual((fim["criadas"], fim["recusadas"]), (total, []))
        self.assertEqual(self.contar("offer_terms"), total)
        self.assertEqual(self.contar("audit_log"), 2 * total)

    def test_uma_retoma_tardia_nao_passa_por_cima_do_que_mudou_depois(self) -> None:
        self.importar(CSV)
        self.acabada()
        # O `OLE-1` nao muda ha uma hora; o `ARR-5` mudou ja depois de este ficheiro entrar.
        self.cursor.execute(
            "UPDATE platform.offer_terms SET atualizado_at = now() - interval '1 hour' "
            " WHERE tenant_id = %s AND sku = 'OLE-1'",
            (self.tenant,),
        )
        self.cursor.execute(
            "INSERT INTO platform.catalog_imports (tenant_id, ficheiro_sha256, publicar, confirmar_variacao, "
            "  linhas, total, criado_por, criado_at, atualizado_at) "
            "VALUES (%s, repeat('a', 64), false, false, %s::jsonb, 2, 'dono-1', "
            "  now() - interval '20 minutes', now() - interval '1 minute')",
            (
                self.tenant,
                json.dumps([{"numero": 2, "sku": "ARR-5", "stock": 99}, {"numero": 3, "sku": "OLE-1", "stock": 7}]),
            ),
        )
        # As duas nasceram agora: a mais recente e a de `criado_at` maior.
        self.cursor.execute(
            "UPDATE platform.catalog_imports SET criado_at = now() - interval '2 hours' "
            " WHERE tenant_id = %s AND estado = 'concluida'",
            (self.tenant,),
        )
        fim = self.acabada()
        self.assertEqual(fim["recusadas"], [{"numero": 2, "sku": "ARR-5", "motivo": "mudou_entretanto"}])
        self.assertEqual({linha[0]: linha[5] for linha in self.catalogo()}, {"ARR-5": 40, "OLE-1": 7})

    def auditadas(self) -> list[tuple]:
        """O que entrou no registo desde a ultima leitura, por ordem: accao, produto e quem."""
        self.cursor.execute(
            "SELECT action, entity_id, actor_type, actor_id, payload_hash FROM platform.audit_log "
            " WHERE tenant_id = %s ORDER BY id OFFSET %s",
            (self.tenant, getattr(self, "lidas", 0)),
        )
        linhas = [tuple(linha) for linha in self.cursor.fetchall()]
        self.lidas = getattr(self, "lidas", 0) + len(linhas)
        self.resumos = [bytes(linha[4]) for linha in linhas]
        return [linha[:4] for linha in linhas]

    def test_mudar_o_nome_ou_a_categoria_deixa_linha(self) -> None:
        """KAM-454: pela importacao e pela conversa, na transaccao da mudanca, com quem a fez."""

        def linha(accao: str, sku: str = "ARR-5") -> tuple:
            return (accao, sku, "owner", "dono-390")

        def resumo(antes: str, depois: str, origem: str, sku: str = "ARR-5") -> bytes:
            return hashlib.sha256("\x1f".join(["product.update", sku, antes, depois, origem]).encode()).digest()

        self.importar(CSV)
        self.acabada()
        self.auditadas()

        # So o nome, em dois produtos: uma linha por produto, e o resumo e o dos dois valores.
        nomes = "sku;nome\nARR-5;Arroz agulha 5 kg\nOLE-1;Óleo de soja 1 L\n"
        self.importar(nomes)
        self.acabada()
        self.assertEqual(self.auditadas(), [linha("product.update"), linha("product.update", "OLE-1")])
        self.assertEqual(
            self.resumos[0],
            resumo(
                'categoria=mercearia,nome="Arroz 5 kg"',
                'categoria=mercearia,nome="Arroz agulha 5 kg"',
                "importacao_do_dono",
            ),
        )
        # O mesmo ficheiro outra vez: nada mudou, nada se regista.
        self.importar(nomes, repetir=True)
        self.assertEqual(self.acabada()["iguais"], 2)
        self.assertEqual(self.auditadas(), [])

        # So a categoria; os dois; e o nome com o preco.
        for ficheiro, esperadas in (
            ("sku;categoria\nARR-5;beleza\n", [linha("product.update")]),
            ("sku;nome;categoria\nARR-5;Arroz 5 kg;mercearia\n", [linha("product.update")]),
            (
                "sku;nome;preco_tipo;preco_kz\nARR-5;Arroz carolino;fixo;13000\n",
                [linha("price.update"), linha("product.update")],
            ),
            ("sku;preco_tipo;preco_kz\nARR-5;fixo;13500\n", [linha("price.update")]),
            ("sku;stock\nARR-5;39\n", [linha("stock.adjust")]),
        ):
            with self.subTest(ficheiro=ficheiro):
                self.importar(ficheiro)
                self.assertEqual(self.acabada()["recusadas"], [])
                self.assertEqual(self.auditadas(), esperadas)

        # A linha que falha depois de escrever o nome desfaz os dois: o nome e o registo.
        self.a_venda("ARR-5")
        self.assertEqual(self.vender("ARR-5", 3)[0], 200)
        self.auditadas()
        self.importar("sku;nome;stock\nARR-5;Outro nome;1\n")
        self.assertEqual([r["motivo"] for r in self.acabada()["recusadas"]], ["abaixo_do_reservado"])
        self.assertEqual(self.catalogo()[0][1], "Arroz carolino")
        self.assertEqual(self.auditadas(), [])

        # Um nome com aspas e barras, pelo ficheiro e pela conversa: a base resume o texto tal como ele e.
        polegadas = r'Caixa 32" A\B'
        self.importar('sku;nome\nOLE-1;"Caixa 32"" A\\B"\n')
        self.assertEqual(self.acabada()["recusadas"], [])
        self.assertEqual(self.catalogo()[1][1], polegadas)
        self.assertEqual(self.auditadas(), [linha("product.update", "OLE-1")])
        escrito = json.dumps(polegadas, ensure_ascii=False)
        self.assertEqual(
            self.resumos[0],
            resumo(
                'categoria=mercearia,nome="Óleo de soja 1 L"',
                f"categoria=mercearia,nome={escrito}",
                "importacao_do_dono",
                "OLE-1",
            ),
        )

        # Pela conversa do dono quem fala com o COM e o assistente, e e ele que fica no registo.
        def conversa(**campos: str) -> list[tuple]:
            corpo = {"sku": "OLE-1", "preco_tipo": "fixo", "preco_minor": "230000", **campos}
            codigo, resposta = self.chamar("upsert-product-draft", corpo, actor="agente")
            self.assertEqual(codigo, 200, resposta)
            linhas = self.auditadas()
            self.assertEqual({linha[1:3] for linha in linhas} - {("OLE-1", "agent")}, set())
            return [linha[0] for linha in linhas]

        self.assertEqual(conversa(nome="Óleo 1 L"), ["product.update"])
        self.assertEqual(
            self.resumos[0],
            resumo(
                f"categoria=mercearia,nome={escrito}", 'categoria=mercearia,nome="Óleo 1 L"', "upsert_rascunho", "OLE-1"
            ),
        )
        self.assertEqual(conversa(nome="Óleo 1 L"), [])
        self.assertEqual(conversa(nome="Óleo 1 L", categoria="beleza"), ["product.update"])
        self.assertEqual(conversa(nome="Óleo", categoria="mercearia"), ["product.update"])
        # So o modo do stock, que e um acerto do stock; e sem o dizer, fica o que estava.
        self.assertEqual(conversa(nome="Óleo", stock_modo="confirmar_dono"), ["stock.adjust"])
        self.assertEqual(conversa(nome="Óleo"), [])

    def codigos(self, tenant: str | None = None) -> dict[str, str | None]:
        self.cursor.execute(
            "SELECT sku, codigo_barras FROM platform.offer_terms WHERE tenant_id = %s", (tenant or self.tenant,)
        )
        return dict(self.cursor.fetchall())

    def test_o_codigo_de_barras_pelo_ficheiro_e_pelo_painel(self) -> None:
        """KAM-385: um codigo por loja, contra a base, e cada mudanca com a sua auditoria."""
        self.importar(
            "sku;nome;preco_tipo;preco_kz;codigo_barras\n"
            "ARR-5;Arroz 5 kg;fixo;12500;4006381333931\n"
            "OLE-1;Oleo 1 L;fixo;2300;0036000291452\n"
            "SAL-1;Sal;fixo;300;4006381333930\n"
        )
        fim = self.acabada()
        self.assertEqual(fim["recusadas"], [{"numero": 4, "sku": "SAL-1", "motivo": "codigo_barras_invalido"}])
        self.assertEqual(self.codigos(), {"ARR-5": "4006381333931", "OLE-1": "0036000291452"})
        self.assertEqual(self.contar("audit_log", "action = 'settings.update'"), 2)

        # O de outro produto, com menos um zero a frente, recusa-se pelos dois caminhos.
        self.importar("sku;codigo_barras\nARR-5;036000291452\n")
        self.assertEqual(
            self.acabada()["recusadas"], [{"numero": 2, "sku": "ARR-5", "motivo": "codigo_barras_de_outro_produto"}]
        )
        oferta = self.chamar("get-offer", {"sku": "ARR-5"})[1]["valor"]
        self.assertEqual(oferta["codigoBarras"], "4006381333931")
        pedido = {"sku": "ARR-5", "versao": oferta["versao"]}
        self.assertEqual(self.chamar("update-offer", {**pedido, "codigo_barras": "036000291452"})[0], 400)
        codigo, gravada = self.chamar("update-offer", {**pedido, "codigo_barras": None})
        self.assertEqual((codigo, gravada["valor"]["codigoBarras"]), (200, None), gravada)
        self.assertEqual(self.codigos()["ARR-5"], None)
        self.assertEqual(self.contar("audit_log", "action = 'settings.update'"), 3)
        # Noutra loja, o mesmo codigo e livre.
        outra = self.loja()
        self.importar("sku;nome;preco_tipo;preco_kz;codigo_barras\nX-1;Outro;fixo;100;036000291452\n", tenant=outra)
        self.acabada(tenant=outra)
        self.assertEqual(self.codigos(outra), {"X-1": "036000291452"})

    def test_a_importacao_de_uma_loja_nao_se_ve_da_outra(self) -> None:
        outra = self.loja()
        self.importar(CSV)
        self.acabada()
        self.assertIsNone(self.estado(tenant=outra))
        self.assertEqual(self.catalogo(outra), [])
        self.assertEqual(self.importar(CSV, tenant=outra)["resultado"], "aceite")
        self.acabada(tenant=outra)


if __name__ == "__main__":
    unittest.main()
