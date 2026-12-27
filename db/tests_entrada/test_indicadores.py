"""Os indicadores de vendas (KAM-412): o *job* e a leitura do COM, como processos de producao.

As contas esperadas estao feitas a mao em `test_um_dia_contra_contas_feitas_a_mao`: e o oraculo, e por
isso nao se derivam de nada. As encomendas semeiam-se ja no estado, com os gatilhos delas parados.
"""

from __future__ import annotations

import datetime
import json
import unittest
import uuid

from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import SEGREDO, EncomendasDoCom

LUANDA = datetime.timezone(datetime.timedelta(hours=1))
LIGADA = {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_INDICADORES": "ligada"}


class TestIndicadores(EncomendasDoCom):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._gatilhos("DISABLE TRIGGER USER")
        cls.addClassCleanup(cls._gatilhos, "ENABLE ALWAYS TRIGGER USER")
        cls.desligado = cls.lancar_com({**LIGADA, "KAMBA_INDICADORES": "1"})

    @classmethod
    def _gatilhos(cls, como: str) -> None:
        # Os da `orders_mirror` sao todos `ENABLE ALWAYS`; o PostgreSQL so aceita `ALWAYS` pelo nome.
        cursor = cls.admin.cursor()
        cursor.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgrelid = 'platform.orders_mirror'::regclass")
        for (nome,) in cursor.fetchall():
            cursor.execute(f"ALTER TABLE platform.orders_mirror {como.replace('USER', nome)}")

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({**LIGADA, **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        factories.aceitar_contratos_vigentes(self.cursor, self.tenant)
        self.cursor.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.canal = factories.canal(self.cursor, self.tenant)
        self.conversas: dict[str, str] = {}

    def setUp(self) -> None:
        super().setUp()
        hoje = datetime.datetime.now(LUANDA).replace(hour=0, minute=0, second=0, microsecond=0)
        self.hoje = hoje

    # ------------------------------------------------------------- sementes

    def ha(self, dias: int, hora: float = 12) -> datetime.datetime:
        """A `hora` de Luanda de ha `dias` dias."""
        return self.hoje - datetime.timedelta(days=dias) + datetime.timedelta(hours=hora)

    def pessoa(self, *, ensaio: bool = False) -> str:
        contacto = factories.contacto(self.cursor, self.tenant)
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) RETURNING id",
            (self.tenant, contacto, self.canal))
        self.conversas[contacto] = str(self.cursor.fetchone()[0])
        if ensaio:
            self.cursor.execute("UPDATE platform.conversations SET is_test = true WHERE id = %s", (self.conversas[contacto],))
        return contacto

    def mensagem(self, quem: str, quando: datetime.datetime, canal: str = "whatsapp") -> None:
        self.cursor.execute(
            "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) "
            "VALUES (%s, %s, %s, %s, 'ola', %s)", (self.tenant, quem, self.conversas[quem], canal, quando))

    def pesquisa(self, quem: str, quando: datetime.datetime, tool: str = "search_catalog", status: str = "ok") -> None:
        self.cursor.execute(
            "INSERT INTO platform.tool_audit (ts, tenant_id, contact_id, tool, klass, args_hash, status, error_code) "
            "VALUES (%s, %s, %s, %s, 'read', decode(repeat('00', 32), 'hex'), %s, %s)",
            (quando, self.tenant, quem, tool, status, None if status == "ok" else "UPSTREAM_TIMEOUT"))

    def carrinho(self, quem: str, quando: datetime.datetime, estado: str, itens: int = 1, *, vencido: bool = False) -> None:
        encomenda = self.encomenda(quem, self.ha(60)) if estado == "encomendado" else None
        self.cursor.execute(
            "INSERT INTO platform.saved_carts (tenant_id, contact_id, draft_id, linhas, total_minor, criado_at, expira_at, estado, "
            " order_id, fechado_at) VALUES (%s, %s, 'd', %s::jsonb, 1, %s, %s, %s, %s, %s)",
            (self.tenant, quem, json.dumps([{"sku": f"s{n}", "qty": 2, "preco_minor": "1"} for n in range(itens)]), quando,
             quando if vencido else self.hoje + datetime.timedelta(days=9), estado, encomenda,
             None if estado == "aberto" else quando))

    def encomenda(self, quem: str, quando: datetime.datetime, estado: str = "aguarda_pagamento", total: int = 1_000,
                  paga_em: int | None = None) -> str:
        """Uma encomenda; `paga_em` sao os segundos ate ao pagamento."""
        paga = None if paga_em is None else quando + datetime.timedelta(seconds=paga_em)
        self.cursor.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, estado, criado_at, "
            " paga_at, paga_via) VALUES (%s, %s, %s, %s, '[]', %s, %s, %s, %s) RETURNING id",
            (self.tenant, quem, uuid.uuid4().hex, total, estado, quando, paga, None if paga is None else "manual_auditado"))
        return str(self.cursor.fetchone()[0])

    def procura(self, dias: int, tipo: str, chave: str, vezes: int) -> None:
        self.cursor.execute(
            "INSERT INTO dat.procura_dia (tenant_id, dia, tipo, chave, vezes) VALUES (%s, %s, %s, %s, %s)",
            (self.tenant, self.ha(dias).date(), tipo, chave, vezes))

    # ------------------------------------------------------------- correr e ler

    def job(self, espera: int = 0, **ambiente: str) -> str:
        """A volta, no processo de producao. Devolve o registo dela."""
        processo = node.lancar(
            "services/com", "src/indicadores/varrer.ts",
            {"KAMBA_ENV": "dev", "KAMBA_INDICADORES": "ligada", "KAMBA_CARRINHO_GUARDADO": "ligada",
             "KAMBA_COM_DB_URL": node.url_da_base("app"), "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"), **ambiente},
            "indicadores")
        codigo = processo.popen.wait(timeout=60)
        self.assertEqual(codigo, espera, processo.diagnostico())
        return processo.parar()

    def ler(self, com=None) -> dict:
        codigo, r = self.chamar("sales-indicators", {}, com, actor="dono")
        self.assertEqual(codigo, 200, f"{r}{(com or self.com).diagnostico()}")
        return r["valor"]

    def janela(self, dias: int, ha: int = 1) -> dict:
        [j] = [j for j in self.ler()["janelas"] if j["dias"] == dias and j["dia"] == self.ha(ha).date().isoformat()]
        return j

    # ------------------------------------------------------------- as contas

    def test_um_dia_contra_contas_feitas_a_mao(self) -> None:
        """Ontem, contado a mao. Cada linha que nao conta diz porque."""
        ana, bia, carla, dono, ensaio = *(self.pessoa() for _ in range(4)), self.pessoa(ensaio=True)
        self.cursor.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (dono, self.tenant))
        # As fontes nasceram ha 40 dias: as janelas todas se sabem.
        for fonte in (self.mensagem, self.pesquisa):
            fonte(ana, self.ha(40))
        self.carrinho(ana, self.ha(40), "largado")

        # Conversas: a Ana comeca uma as 9h, e as 10h e a mesma; a Bia escreveu na vespera as 23h e a 1h e a mesma;
        # a Carla escreveu ha mais de 24 horas, e comeca outra. Duas.
        self.mensagem(ana, self.ha(1, 9))
        self.mensagem(ana, self.ha(1, 10))
        self.mensagem(bia, self.ha(2, 23))
        self.mensagem(bia, self.ha(1, 1))
        self.mensagem(carla, self.ha(2, 9))
        self.mensagem(carla, self.ha(1, 9.5))
        self.mensagem(bia, self.ha(1, 2), canal="painel")
        # Pesquisas: tres, de duas pessoas. A que falhou e a de outra tool nao contam.
        self.pesquisa(ana, self.ha(1, 9))
        self.pesquisa(ana, self.ha(1, 23.99))
        self.pesquisa(bia, self.ha(1, 0))
        self.pesquisa(carla, self.ha(1), status="erro")
        self.pesquisa(carla, self.ha(1), tool="get_price_stock")
        # Carrinhos: cinco, com 2 + 1 + 1 + 1 + 3 artigos, de tres pessoas. Um deu encomenda; abandonados sao o
        # largado e o que passou do prazo; o trocado por outro e o que ainda esta aberto nao se decidem.
        self.carrinho(ana, self.ha(1, 9), "encomendado", 2)
        self.carrinho(bia, self.ha(1, 9), "largado")
        self.carrinho(bia, self.ha(1, 10), "aberto", vencido=True)
        self.carrinho(carla, self.ha(1, 9), "substituido")
        self.carrinho(carla, self.ha(1, 10), "aberto", 3)
        # Encomendas: seis, de tres pessoas. Pagas tres, de duas: 60 s, 600 s e dois dias. O valor delas soma
        # 1 000 + 2 000 + 4 001 = 7 001. Uma cancelada, uma expirada e uma por pagar.
        self.encomenda(ana, self.ha(1, 0), "paga", 1_000, 60)
        self.encomenda(ana, self.ha(1, 9), "reembolsada", 2_000, 600)
        self.encomenda(bia, self.ha(1, 10), "paga", 4_001, 2 * 86_400)
        self.encomenda(bia, self.ha(1, 11), "cancelada", 9_000)
        self.encomenda(carla, self.ha(1, 12), "expirada", 9_000)
        self.encomenda(carla, self.ha(1, 23.99), "aguarda_pagamento", 9_000)
        # Nem hoje, nem anteontem, nem a apagada.
        self.encomenda(ana, self.ha(0, 0), "paga", 5_000, 1)
        self.encomenda(ana, self.ha(2, 23.99), "paga", 5_000, 1)
        self.cursor.execute("UPDATE platform.orders_mirror SET deleted_at = now() WHERE id = %s",
                            (self.encomenda(ana, self.ha(1), "paga", 5_000, 1),))
        # O dono e o ensaio da loja nao sao clientes.
        for quem in (dono, ensaio):
            self.mensagem(quem, self.ha(1))
            self.pesquisa(quem, self.ha(1))
            self.carrinho(quem, self.ha(1), "largado")
            self.encomenda(quem, self.ha(1), "paga", 5_000, 1)

        self.job()
        desde = self.ha(40).date().isoformat()
        self.assertEqual(self.janela(1), {
            "dia": self.ha(1).date().isoformat(), "dias": 1,
            "conversas": 2, "conversasDesde": desde,
            "consultas": 3, "clientesConsulta": 2, "consultasDesde": desde,
            "carrinhos": 5, "carrinhosItens": 8, "carrinhosEncomendados": 1, "carrinhosAbandonados": 2,
            "clientesCarrinho": 3, "carrinhosDesde": desde,
            "pedidosCriados": 6, "clientesPedido": 3, "pedidosPagos": 3, "clientesPago": 2,
            "pedidosCancelados": 1, "pedidosExpirados": 1, "gmvPagoMinor": "7001", "pagoMedianaS": 600,
            # A de 2 000 foi devolvida por inteiro (KAM-520).
            "devolvidoMinor": "2000", "pedidosDevolvidos": 1,
        })
        # Em sete dias entra a de anteontem, que e da Ana: mais uma encomenda, e a mesma pessoa.
        sete = self.janela(7)
        self.assertEqual((sete["pedidosCriados"], sete["clientesPedido"], sete["pedidosPagos"], sete["clientesPago"]), (7, 3, 4, 2))

    def test_duas_fichas_fundidas_sao_uma_pessoa(self) -> None:
        """A encomenda, a pesquisa e as mensagens ficam na ficha antiga; a cadeia tem duas fusoes."""
        primeira, segunda, ultima = self.pessoa(), self.pessoa(), self.pessoa()
        for n, quem in enumerate((primeira, segunda, ultima)):
            self.mensagem(quem, self.ha(2, 9 + n))
            self.pesquisa(quem, self.ha(2, 9 + n))
            self.carrinho(quem, self.ha(2, 9 + n), "largado")
            self.encomenda(quem, self.ha(2, 9 + n), "paga", 1_000, 60)
        factories.fundir_contacto(self.cursor, self.tenant, primeira, segunda)
        factories.fundir_contacto(self.cursor, self.tenant, segunda, ultima)
        self.job()
        j = self.janela(7)
        self.assertEqual((j["conversas"], j["clientesConsulta"], j["clientesCarrinho"], j["clientesPedido"], j["clientesPago"]),
                         (1, 1, 1, 1, 1))
        self.assertEqual((j["consultas"], j["pedidosCriados"]), (3, 3))
        # A que ficou e a do dono: a historia das outras duas tambem e dele.
        self.cursor.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (ultima, self.tenant))
        self.job()
        j = self.janela(7)
        self.assertEqual((j["conversas"], j["consultas"], j["carrinhos"], j["pedidosCriados"]), (0, 0, 0, 0))

    def test_o_telefone_que_o_dono_trocou_continua_a_nao_ser_cliente(self) -> None:
        antigo = self.pessoa()
        self.encomenda(antigo, self.ha(2))
        self.cursor.execute("UPDATE platform.contacts SET papel_mudou_at = now() WHERE contact_id = %s", (antigo,))
        self.job()
        self.assertEqual(self.janela(7)["pedidosCriados"], 0)

    def test_um_carrinho_por_fechar_de_quem_encomendou_depois_nao_e_abandonado(self) -> None:
        quem, outro = self.pessoa(), self.pessoa()
        for q in (quem, outro):
            self.carrinho(q, self.ha(3), "aberto", vencido=True)
        self.cursor.execute("UPDATE platform.saved_carts SET mexido_at = criado_at WHERE tenant_id = %s", (self.tenant,))
        self.encomenda(quem, self.ha(2))
        self.encomenda(outro, self.ha(4))
        self.job()
        j = self.janela(7)
        self.assertEqual((j["carrinhos"], j["carrinhosAbandonados"], j["carrinhosEncomendados"]), (2, 1, 0))

    def test_as_janelas_sao_trinta_dias_quatro_semanas_e_o_mes(self) -> None:
        quem = self.pessoa()
        for dias in (1, 7, 8, 28, 29, 30, 31):
            self.encomenda(quem, self.ha(dias))
        self.job()
        lido = self.ler()
        self.assertEqual((lido["ate"], lido["atrasado"]), (self.ha(1).date().isoformat(), False))
        por = lambda dias: [j["pedidosCriados"] for j in lido["janelas"] if j["dias"] == dias]  # noqa: E731
        self.assertEqual(por(7), [2, 1, 0, 1])
        self.assertEqual(por(30), [6])
        self.assertEqual((len(por(1)), sum(por(1))), (30, 6))

    def test_repetir_a_volta_da_o_mesmo_e_uma_encomenda_paga_depois_muda_o_dia_dela(self) -> None:
        quem = self.pessoa()
        encomenda = self.encomenda(quem, self.ha(10))
        self.job()
        antes = self.ler()["janelas"]
        self.job()
        self.assertEqual(self.ler()["janelas"], antes)
        self.cursor.execute("SELECT count(*) FROM dat.agg_tenant_dia WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 35)  # 30 dias, 4 semanas e o mes: o desenho, a mao
        self.cursor.execute("UPDATE platform.orders_mirror SET estado = 'paga', paga_at = now(), paga_via = 'manual_auditado' "
                            "WHERE id = %s", (encomenda,))
        self.job()
        self.assertEqual((self.janela(1, 10)["pedidosPagos"], self.janela(30)["pedidosPagos"]), (1, 1))

    def test_a_que_o_cliente_trocou_por_uma_versao_nova_conta_uma_vez(self) -> None:
        """KAM-411: aceitar uma correccao cancela a encomenda de antes, e a venda e a mesma."""
        quem = self.pessoa()
        antes, nova = self.encomenda(quem, self.ha(1), "cancelada"), self.encomenda(quem, self.ha(1))
        self.encomenda(quem, self.ha(1), "cancelada")
        self.cursor.execute(
            "INSERT INTO platform.order_corrections (tenant_id, order_id, tipo, motivo, estado, linhas, entrega_modo, entrega_minor, "
            " total_minor, currency, nova_order_id, actor_kind, actor_id, resolvida_at) "
            "VALUES (%s, %s, 'versao_nova', 'outro', 'aceite', '[{\"sku\": \"a\", \"qty\": 1}]', 'levantamento', 0, 1000, 'AOA', %s, "
            " 'dono', 'd', now())", (self.tenant, antes, nova))
        self.job()
        ontem = self.janela(1)
        self.assertEqual((ontem["pedidosCriados"], ontem["pedidosCancelados"]), (2, 1))

    def falta(self, encomenda: str, valor: int, *, devolvida: bool = True) -> None:
        self.cursor.execute(
            "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
            "VALUES (%s, %s, now(), 'loja', 'dono', 'd') ON CONFLICT DO NOTHING", (self.tenant, encomenda))
        self.cursor.execute(
            "INSERT INTO platform.order_missing_items (tenant_id, order_id, linhas, valor_minor, resolucao, resolvida_at, resolvida_por, "
            " escolha, escolhida_at, actor_kind, actor_id, devolvida_at, devolvida_por) "
            "VALUES (%s, %s, '[{\"sku\": \"a\"}]', %s, 'seguir_sem_ele', now(), 'd', 'seguir_sem_ele', now(), 'dono', 'd', %s, %s)",
            (self.tenant, encomenda, valor, *((self.ha(0), "d") if devolvida else (None, None))))

    def parte(self, encomenda: str, valor: int, desfecho: str | None, *, da_correccao: bool = True) -> None:
        """Um caso de reembolso e o que o dono decidiu; sem correcção, é dinheiro recebido a mais."""
        evento = str(uuid.uuid4())
        if da_correccao:
            self.cursor.execute(
                "INSERT INTO platform.order_corrections (tenant_id, order_id, tipo, motivo, estado, valor_minor, currency, "
                " pedido_evento_id, actor_kind, actor_id) "
                "VALUES (%s, %s, 'reembolso_parcial', 'outro', 'pedida', %s, 'AOA', %s, 'dono', 'd')",
                (self.tenant, encomenda, valor, evento))
        self.cursor.execute(
            "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
            "VALUES (%s, %s, %s, %s, 'aberto', %s) RETURNING id",
            (self.tenant, encomenda, "correccao_da_loja" if da_correccao else "pagamento_duplicado", valor, evento))
        [caso] = self.cursor.fetchone()
        if desfecho is not None:
            self.cursor.execute(
                "INSERT INTO platform.refund_decisions (tenant_id, refund_case_id, desfecho, motivo_da_falha, actor_type, actor_id) "
                "VALUES (%s, %s, %s, %s, 'owner', %s)",
                (self.tenant, caso, desfecho, "outro" if desfecho == "falhou" else None, self.tenant))

    def test_so_o_que_a_loja_ja_devolveu_sai_das_vendas(self) -> None:
        """KAM-520: as partes contam-se pelo que a loja registou, no dia da encomenda."""
        quem = self.pessoa()
        uma = self.encomenda(quem, self.ha(1), "paga", 10_000, 60)
        # 1 000 de um artigo em falta, 500 devolvidos e 300 em crédito: 1 800.
        self.falta(uma, 1_000)
        self.parte(uma, 500, "reembolsado")
        self.parte(uma, 300, "credito")
        # Por devolver, que falhou, que foi engano, e o que se recebeu a mais: nada disto saiu da encomenda.
        outra = self.encomenda(quem, self.ha(1), "paga", 6_000, 60)
        self.falta(outra, 40, devolvida=False)
        for desfecho in (None, "falhou", "engano"):
            self.parte(outra, 70, desfecho)
        self.parte(outra, 6_000, "reembolsado", da_correccao=False)
        # Toda em partes: devolvida por inteiro. E a que não custou nada não o é.
        toda = self.encomenda(quem, self.ha(1), "paga", 800, 60)
        self.parte(toda, 800, "reembolsado")
        self.encomenda(quem, self.ha(1), "paga", 0, 60)
        # A que não chegou a ser paga não conta, mesmo com uma falta marcada.
        por_pagar = self.encomenda(quem, self.ha(1), "paga", 5_000, 60)
        self.falta(por_pagar, 5_000)
        self.cursor.execute("UPDATE platform.orders_mirror SET estado = 'cancelada', paga_at = NULL, paga_via = NULL WHERE id = %s",
                            (por_pagar,))
        self.job()
        ontem = self.janela(1)
        self.assertEqual((ontem["pedidosPagos"], ontem["gmvPagoMinor"]), (4, "16800"))
        self.assertEqual((ontem["devolvidoMinor"], ontem["pedidosDevolvidos"]), ("2600", 1))
        self.assertEqual(self.janela(30)["devolvidoMinor"], "2600")

    def test_uma_devolucao_acima_do_total_nao_poe_as_vendas_negativas(self) -> None:
        encomenda = self.encomenda(self.pessoa(), self.ha(1), "paga", 1_000, 60)
        self.falta(encomenda, 900)
        self.parte(encomenda, 900, "reembolsado")
        self.job()
        ontem = self.janela(1)
        self.assertEqual((ontem["devolvidoMinor"], ontem["pedidosDevolvidos"]), ("1000", 1))

    # ------------------------------------------------------------- sem dados

    def test_o_que_nao_se_sabe_e_nulo_e_o_que_se_sabe_e_zero(self) -> None:
        quem = self.pessoa()
        self.job()
        vazia = self.janela(30)
        for campo in ("conversas", "consultas", "clientesConsulta", "carrinhos", "carrinhosAbandonados", "pagoMedianaS"):
            self.assertIsNone(vazia[campo], campo)
        self.assertEqual((vazia["pedidosCriados"], vazia["gmvPagoMinor"]), (0, "0"))
        self.assertIsNone(self.ler()["procura"])
        # A fonte nasce ha 5 dias: antes nao se sabe, no dia sabe-se, e depois dele o zero e zero.
        self.mensagem(quem, self.ha(5))
        self.pesquisa(quem, self.ha(5))
        self.carrinho(quem, self.ha(5), "largado")
        self.job()
        for campo in ("conversas", "consultas", "carrinhos"):
            self.assertEqual([self.janela(1, n)[campo] for n in (6, 5, 4)], [None, 1, 0], campo)
        self.assertEqual(self.janela(30)["carrinhosDesde"], self.ha(5).date().isoformat())

    def test_com_o_carrinho_guardado_desligado_os_carrinhos_nao_se_sabem(self) -> None:
        self.carrinho(self.pessoa(), self.ha(5), "largado")
        self.job(KAMBA_CARRINHO_GUARDADO="")
        self.assertIsNone(self.janela(30)["carrinhos"])

    def test_antes_da_primeira_volta_nao_ha_contas_e_uma_volta_em_falta_diz_se(self) -> None:
        self.assertEqual(self.ler(), {
            "ate": None, "calculadoAt": None, "atrasado": False, "janelas": [], "procuraDesde": None, "procura": None})
        self.job()
        self.cursor.execute("UPDATE dat.agg_tenant_dia SET dia = dia - 100 WHERE tenant_id = %s", (self.tenant,))
        self.assertTrue(self.ler()["atrasado"])

    # ------------------------------------------------------------- mais procurados

    def test_os_mais_procurados_de_cada_janela_com_o_minimo(self) -> None:
        self.cursor.execute("INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, estado) "
                            "VALUES (%s, 'p2', 'Feijao', 'sob_consulta', 'publicado')", (self.tenant,))
        for ha, tipo, chave, vezes in (
            (1, "termo", "arroz", 2), (7, "termo", "arroz", 1), (8, "termo", "arroz", 5), (2, "termo", "feijao", 4),
            (3, "termo", "oleo", 2), (0, "termo", "hoje", 9), (31, "termo", "velho", 9),
            (1, "produto", "ARR-5", 3), (2, "produto", "p2", 2), (2, "produto", "ja-nao-ha", 7),
        ):
            self.procura(ha, tipo, chave, vezes)
        self.job()
        lido = self.ler()
        item = lambda nome, vezes: {"nome": nome, "vezes": vezes}  # noqa: E731
        self.assertEqual(lido["procura"]["7"], {
            "termos": [item("feijao", 4), item("arroz", 3)], "produtos": [item("Arroz 5 kg", 3)], "encontrados": 12})
        self.assertEqual(lido["procura"]["30"]["termos"], [item("arroz", 8), item("feijao", 4)])
        self.assertEqual(lido["procuraDesde"], self.ha(31).date().isoformat())

    def test_uma_janela_sem_registo_nenhum_e_sem_dados_e_nao_zero(self) -> None:
        """A contagem esteve desligada na ultima semana."""
        self.procura(20, "termo", "arroz", 3)
        self.job()
        procura = self.ler()["procura"]
        self.assertIsNone(procura["7"])
        self.assertEqual((procura["30"]["encontrados"], len(procura["30"]["termos"])), (0, 1))

    # ------------------------------------------------------------- de quem e

    def test_a_loja_ao_lado_nao_entra_nas_contas_nem_na_leitura(self) -> None:
        vizinha = self.tenant
        quem = self.pessoa()
        self.mensagem(quem, self.ha(1))
        self.pesquisa(quem, self.ha(1))
        self.carrinho(quem, self.ha(1), "largado")
        self.encomenda(quem, self.ha(1), "paga", 77_700, 60)
        self.procura(1, "termo", "segredo", 9)
        self.nova_loja()
        self.job()
        minha = self.ler()
        self.assertEqual({j["pedidosCriados"] for j in minha["janelas"]}, {0})
        self.assertEqual({(j["conversas"], j["consultas"], j["carrinhos"]) for j in minha["janelas"]}, {(None, None, None)})
        self.assertIsNone(minha["procura"])
        self.tenant = vizinha
        self.assertEqual(self.janela(30)["gmvPagoMinor"], "77700")

    def test_so_o_dono_e_a_operacao_leem_e_so_com_a_flag(self) -> None:
        for actor, esperado in (("dono", 200), ("ops", 200), ("agente", 400), ("cliente", 400)):
            self.assertEqual(self.chamar("sales-indicators", {}, actor=actor)[0], esperado, actor)
        self.assertEqual(self.chamar("sales-indicators", {}, self.desligado, actor="dono")[0], 501)

    # ------------------------------------------------------------- a volta

    def test_desligada_a_volta_nao_escreve_nada(self) -> None:
        self.assertIn("indicadores_desligados", self.job(KAMBA_INDICADORES="", KAMBA_COM_OPS_DB_URL=""))
        self.assertEqual(self.ler()["janelas"], [])

    def test_uma_loja_que_falha_nao_para_as_outras_e_a_volta_diz_que_falhou(self) -> None:
        falha = self.tenant
        self.cursor.execute(
            f"ALTER TABLE dat.agg_tenant_dia ADD CONSTRAINT ensaio_ck CHECK (tenant_id <> '{falha}') NOT VALID")
        self.addCleanup(self.cursor.execute, "ALTER TABLE dat.agg_tenant_dia DROP CONSTRAINT ensaio_ck")
        self.nova_loja()
        self.assertIn(falha, self.job(espera=1))
        self.assertEqual(len(self.ler()["janelas"]), 35)
        self.tenant = falha
        self.assertEqual(self.ler()["janelas"], [])

    def test_uma_loja_encerrada_nao_tem_contas_e_o_que_passa_de_36_meses_sai(self) -> None:
        self.procura(1, "termo", "novo", 1)
        self.procura(1100, "termo", "velho", 1)
        self.job()
        self.cursor.execute("SELECT chave FROM dat.procura_dia WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([x[0] for x in self.cursor.fetchall()], ["novo"])
        self.nova_loja()
        self.cursor.execute("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = %s", (self.tenant,))
        self.job()
        self.assertEqual(self.ler()["janelas"], [])


if __name__ == "__main__":
    unittest.main()
