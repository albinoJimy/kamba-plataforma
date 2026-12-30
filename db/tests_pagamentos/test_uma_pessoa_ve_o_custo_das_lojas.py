"""O que cada loja custou num mes, na consola (KAM-081, `0213`).

O custo de cada linha mede-se em `db/tests/test_custo_schema.py`, sobre a vista. Aqui, o que a consola junta e as contas que faz com
isso: valores conhecidos, a loja do lado, o mes do lado e quem pode ler.
"""

from __future__ import annotations

import datetime
import json
import uuid

from tests import factories
from tests.base import PRIVILEGIO_INSUFICIENTE
from tests.portao import bg, na_base, na_consola
from tests_pagamentos.test_subscricao_e_billing import PRECO, ComBilling

ESTE = datetime.datetime.now(bg.LUANDA).date().replace(day=1)
#: O mes que se mede: o anterior, que ja acabou.
MES = (ESTE - datetime.timedelta(days=1)).replace(day=1)
LER = "SELECT platform.custo_das_lojas_ler(%s)"


def as_12(dia: datetime.date) -> datetime.datetime:
    return datetime.datetime(dia.year, dia.month, dia.day, 12, tzinfo=bg.LUANDA)


class ComCustos(ComBilling):
    def chamada(self, loja: str, usd: str | None, quando: datetime.datetime) -> None:
        self.semente.execute(
            "INSERT INTO dat.llm_call_log (ts, tenant_id, trace_id, vertical, no_grafo, papel, graph_version, modelo, fornecedor, "
            "tokens_in, tokens_out, tokens_cache, custo_usd, latencia_ms, resultado) "
            "VALUES (%s, %s, %s, 'vendedor', 'no_de_teste', 'chat', '1.0.0', 'modelo-de-teste', 'fornecedor_de_teste', 9, 9, 0, %s, 1, 'ok')",
            (quando, loja, str(uuid.uuid4()), usd))

    def aviso(self, loja: str, canal: str, entregue: datetime.datetime | None) -> None:
        self.semente.execute(
            "INSERT INTO platform.owner_notices (tenant_id, gatilho, episodio, chave, canal, estado, entregue_at, criado_at) "
            "VALUES (%s, 'inactividade', 'ensaio', %s, %s, %s, %s, %s)",
            (loja, uuid.uuid4().bytes * 2, canal, "entregue" if entregue else "pendente", entregue, entregue or as_12(MES)))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.owner_notices WHERE tenant_id = %s", (loja,))

    def mensagem(self, loja: str, quando: datetime.datetime, categoria: str = "service") -> None:
        canal, contacto = factories.canal(self.semente, loja), factories.contacto(self.semente, loja)
        conversa = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id) VALUES (%s, %s, %s, %s)",
            (conversa, loja, contacto, canal))
        self.semente.execute(
            "INSERT INTO platform.outbound_messages (id, tenant_id, channel_id, contact_id, conversation_id, idempotency_key, wamid, "
            "kind, state, pricing, created_at, delivered_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, 'service', 'delivered', %s, %s, %s)",
            (str(uuid.uuid4()), loja, canal, contacto, conversa, f"chave-{uuid.uuid4()}", f"wamid.ENSAIO{uuid.uuid4().hex[:12]}",
             json.dumps({"billable": True, "category": categoria}), quando, quando))
        for tabela in ("tenant_channels", "contacts", "conversations", "outbound_messages"):
            self.addCleanup(self.semente.execute, f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (loja,))

    def imagem(self, loja: str, usd: str, quando: datetime.datetime) -> None:
        self.semente.execute(
            "INSERT INTO platform.image_jobs (tenant_id, origem_ref, operacao, provider, idempotency_key, estado, versao_ref, latencia_ms, "
            "custo_usd, criado_at) VALUES (%s, %s, 'cutout', 'photoroom', %s, 'concluido', %s, 1, %s, %s)",
            (loja, f"t/{loja}/catalogo/a", uuid.uuid4().hex, f"t/{loja}/foto/v", usd, quando))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.image_jobs WHERE tenant_id = %s", (loja,))

    def lido(self, mes: datetime.date) -> dict:
        lido = na_base(self.tenant, LER, mes)
        return lido if isinstance(lido, dict) else json.loads(lido)

    def da_loja(self, texto: str, loja: str) -> str:
        """So as linhas desta loja: noutros ensaios ha outras."""
        depois = texto.split(f"loja {loja} ", 1)[1]
        return depois.split("\nloja ")[0].split("\ncusto fixo")[0]


class TestOCustoDeCadaLoja(ComCustos):
    def test_o_que_custou_o_que_pagou_e_o_que_deixou(self) -> None:
        meio, outra = as_12(MES + datetime.timedelta(days=14)), self.criar_tenant()
        cobranca = self.cobranca_do_ciclo(self.abrir(inicio=MES.isoformat(), fim=ESTE.isoformat()))
        for usd in ("0.3", "0.2"):
            self.chamada(self.tenant, usd, meio)
        self.imagem(self.tenant, "0.01", meio)
        self.mensagem(self.tenant, meio)
        for canal, entregue in (("sms", meio), ("sms", meio), ("sms", None), ("painel", meio)):
            self.aviso(self.tenant, canal, entregue)
        # Do mes seguinte e do anterior, e da loja do lado: nada disto conta para esta.
        for fora in (as_12(ESTE), as_12(MES - datetime.timedelta(days=1))):
            self.chamada(self.tenant, "7", fora)
            self.imagem(self.tenant, "7", fora)
            self.aviso(self.tenant, "sms", fora)
        self.chamada(outra, "0.05", meio)
        self.chamada(outra, None, meio)

        codigo, texto = na_consola("ana", f"custos {MES:%Y-%m} 100 1000")
        self.assertEqual(codigo, 0, texto)
        esta = self.da_loja(texto, self.tenant)
        for pedaco in ("cobrou-se 10 000 Kz, e pagou 0 Kz",
                       "custou-nos 566 Kz: modelo 500 Kz (2 chamadas), 2 SMS 56 Kz, imagens 10 Kz",
                       "deixou -566 Kz para o custo fixo", "Meta 4 Kz"):
            self.assertIn(pedaco, esta)
        self.assertIn("ATENCAO: 1 SMS sem resposta", esta)
        self.assertNotIn("sem preco", esta)
        do_lado = self.da_loja(texto, outra)
        for pedaco in ("nada se cobrou neste mes", "custou-nos 50 Kz", "deixou -50 Kz", "ATENCAO: 1 chamadas"):
            self.assertIn(pedaco, do_lado)
        self.assertIn("custo fixo por mes: 100 000 Kz\n", texto)
        self.assertNotIn("AINDA NAO ACABOU", texto)

        # Cobrar nao e receber: so deixa alguma coisa depois de o dinheiro entrar.
        self.appendar(self.pay, cobranca, self.conta, "pagamento_confirmado", p_valor_minor=PRECO,
                      p_provider_event_id=f"evt-{uuid.uuid4()}")
        self.pay.execute("UPDATE platform.billing_cycles SET estado = 'paga' WHERE tenant_id = %s", (self.tenant,))
        self.confirmar(self.pay, self.tenant)
        self.assertIn("deixou 9 434 Kz para o custo fixo", self.da_loja(na_consola("ana", f"custos {MES:%Y-%m} 100 1000")[1], self.tenant))

    def test_o_mes_por_omissao_e_o_de_hoje_e_diz_que_nao_acabou(self) -> None:
        codigo, texto = na_consola("ana", "custos")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (f"custos de {ESTE:%Y-%m}, a 981 Kz por dolar: O MES AINDA NAO ACABOU", "461 070 Kz a 716 130 Kz", "ESTIMATIVA",
                       "so se diz de um mes que ja acabou"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("lojas a pagar", texto)

    def da_api(self, mes: datetime.date, loja: str | None = None) -> dict | None:
        return next((l for l in self.lido(mes)["lojas"] if l["loja"] == (loja or self.tenant)), None)

    def test_a_cobranca_conta_so_no_mes_em_que_comeca_e_se_nao_foi_anulada(self) -> None:
        antes = (MES - datetime.timedelta(days=1)).replace(day=1)
        self.abrir(inicio=MES.isoformat(), fim=ESTE.isoformat())
        for mes in (antes, MES):
            self.chamada(self.tenant, "1", as_12(mes))
        self.assertEqual([self.da_api(m)["cobrado_minor"] for m in (antes, MES, ESTE)], [None, PRECO, None])
        self.semente.execute("UPDATE platform.billing_cycles SET estado = 'anulado' WHERE tenant_id = %s", (self.tenant,))
        self.assertIsNone(self.da_api(MES)["cobrado_minor"])

    def test_a_assinatura_nao_poe_a_loja_num_mes_em_que_nao_existia(self) -> None:
        self.assertIsNone(self.da_api(MES))
        self.assertIsNotNone(self.da_api(ESTE))
        self.semente.execute("UPDATE platform.subscriptions SET estado = 'cancelada' WHERE tenant_id = %s", (self.tenant,))
        self.assertIsNone(self.da_api(ESTE))

    def test_a_mensagem_sem_preco_nao_se_diz_do_nosso_custo(self) -> None:
        self.mensagem(self.tenant, as_12(MES), "categoria_nova")
        loja = self.da_api(MES)
        self.assertEqual((loja["sem_preco"], loja["meta_sem_preco"]), (0, 1))

    def test_a_base_e_a_do_ultimo_dia_do_mes(self) -> None:
        for mes, base in ((datetime.date(2026, 11, 1), None), (datetime.date(2026, 12, 1), 4_500_000)):
            self.assertEqual(self.lido(mes)["base_minor"], base)

    def test_a_base_so_aceita_o_primeiro_dia_de_um_mes(self) -> None:
        for mes in (datetime.date(2026, 12, 2), None):
            with self.subTest(mes=mes), self.assertRaisesRegex(Exception, "23514"):
                na_base(self.tenant, LER, mes)

    def test_nada_do_que_sai_e_de_um_cliente(self) -> None:
        self.chamada(self.tenant, "0.1", as_12(MES))
        [loja] = [l for l in self.lido(MES)["lojas"] if l["loja"] == self.tenant]
        self.assertEqual(set(loja), {"loja", "nome", "modelo_usd", "chamadas", "meta_usd", "sem_preco", "meta_sem_preco", "imagens_usd",
                                     "sms", "sms_incertos",
                                     "teste_ate", "cobrado_minor", "pago_minor"})

    def test_so_a_chave_de_pagamentos_o_le(self) -> None:
        for perfil in ("nomes", "documentos"):
            self.assertNotIn("custo fixo", na_consola("eva", "custos", perfil=perfil)[1])
        for papel in ("app", "pay", "batch", "audit"):
            with self.subTest(papel=papel):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor_papel(papel, self.tenant), LER, (MES,))


class TestAsContas(ComCustos):
    """Sem base: o que a consola faz com o que leu."""

    LOJA = {"loja": "l", "nome": "n", "modelo_usd": "5", "chamadas": 9, "meta_usd": "0", "sem_preco": 0, "meta_sem_preco": 0, "imagens_usd": "0",
            "sms": 0, "sms_incertos": 0, "teste_ate": None, "cobrado_minor": None, "pago_minor": 0}

    def contas(self, base: int | None, lojas: list[dict], fixo: str = "", mes: str = MES.isoformat()) -> str:
        return "\n".join(bg._mostrar_custos({"lojas": lojas, "base_minor": base}, mes, fixo, "1000"))

    def test_quantas_lojas_pagam_o_custo_fixo(self) -> None:
        barata = {**self.LOJA, "modelo_usd": "1"}
        # 45 000 - 5 000 da mais cara = 40 000 por loja.
        for fixo, dito in (("400", "fixo 10 lojas"), ("401", "fixo 11 lojas"), ("", "fixo 12 a 19 lojas")):
            with self.subTest(fixo=fixo):
                self.assertIn(dito, self.contas(4_500_000, [barata, self.LOJA], fixo))
        self.assertIn("nenhum numero de lojas", self.contas(400_000, [self.LOJA]))
        self.assertNotIn("lojas a pagar", self.contas(None, [self.LOJA]))
        self.assertIn("nenhuma loja custou nem pagou nada", self.contas(4_500_000, []))

    def test_a_loja_em_teste_e_o_registo_que_se_apaga(self) -> None:
        self.assertIn("em teste ate", self.contas(None, [{**self.LOJA, "teste_ate": ESTE.isoformat()}]))
        self.assertNotIn("em teste ate", self.contas(None, [{**self.LOJA, "teste_ate": MES.isoformat()}]))
        antigo = (ESTE - datetime.timedelta(days=150)).replace(day=1).isoformat()
        self.assertIn("conta por baixo", self.contas(None, [self.LOJA], mes=antigo))
        self.assertNotIn("conta por baixo", self.contas(None, [self.LOJA]))

    def test_o_que_se_escreve_mal_nao_chega_a_base(self) -> None:
        depois = (ESTE + datetime.timedelta(days=32)).strftime("%Y-%m")
        for linha in ("2026-13", "dezembro", depois, "2020-01", f"{MES:%Y-%m} -5", f"{MES:%Y-%m} 0", f"{MES:%Y-%m} 600 nan",
                      f"{MES:%Y-%m} 600 0", f"{MES:%Y-%m} 600 981 mais"):
            with self.subTest(linha=linha):
                self.assertEqual(na_consola("ana", f"custos {linha}")[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(bg.pedido_de_pagamentos(f"custos {MES:%Y-%m} 600,50 981.475", input).dados,
                         (MES.isoformat(), "600.50", "981.475"))
