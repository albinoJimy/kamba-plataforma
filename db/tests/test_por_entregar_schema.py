"""O dinheiro pago e por entregar, contra a base (KAM-676, revisao `0234`).

O que so uma base prova: o que conta e o que liberta, a paragem com duas queixas, o que a cobranca recusa, o caso que um «nao
recebi» abre e as duas respostas da KAMBA, o isolamento entre lojas e a descida. A corrida entre duas compras esta em
`db/tests_lote/test_por_entregar_concorrencia.py`.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pg8000.dbapi
from tests import factories
from tests.base import VIOLACAO_DE_CHECK, ComBase, alembic, alembic_ok, em_head, exigir_base_descartavel, sqlstate

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_dinheiro_por_entregar.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
LIMITE, TECTO = 25_000_000, 5_000_000
TABELAS = ("orders_mirror", "order_deliveries", "order_preparations")
CABE = "SELECT platform.por_entregar_cabe(%s, %s, %s, %s)"


def encomenda(cursor, tenant: str, estado: str = "paga", meio: str | None = "transferencia", total: int = 1_000_000,
              ha: str = "1 hour", recebeu: bool | None = None, contacto: str | None = None, por: str = "dono",
              paga: bool | None = None) -> str:
    """Uma encomenda em qualquer estado, sem os passos dela: o que se mede aqui e a conta, e nao o caminho."""
    contacto = contacto or factories.contacto(cursor, tenant)
    for tabela in TABELAS:
        cursor.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
    paga = paga if paga is not None else estado in ("paga", "em_entrega", "entrega_falhada", "entregue", "em_disputa", "reembolso_pendente", "reembolsada")
    entregue = estado in ("entregue", "em_disputa", "reembolso_pendente", "reembolsada")
    cursor.execute(
        "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, meio_pagamento, "
        "  entrega_modo, estado, paga_at, paga_via, entregue_at, entrega_confirmada_por) "
        "VALUES (%s, %s, %s, %s, '[{\"sku\": \"a\"}]'::jsonb, %s, 'entrega', %s, CASE WHEN %s THEN now() END, "
        "        CASE WHEN %s THEN 'manual_auditado' END, CASE WHEN %s THEN now() - %s::interval END, CASE WHEN %s THEN %s END) "
        "RETURNING id::text",
        (tenant, contacto, uuid.uuid4().hex, total, meio, estado, paga, paga, entregue, ha, entregue, por))
    ident = cursor.fetchone()[0]
    if entregue:
        cursor.execute("INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
                       "VALUES (%s, %s, now(), 'loja', 'dono', 'dono-1')", (tenant, ident))
        cursor.execute(
            "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, recebido_por, entregue_at, prazo_at, actor_kind, "
            "  actor_id) VALUES (%s, %s, 'entregue', 'cliente', now() - %s::interval, now(), 'dono', 'dono-1')",
            (tenant, ident, ha))
    for tabela in TABELAS:
        cursor.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")
    if recebeu is not None:
        responder(cursor, tenant, ident, recebeu)
    return ident


def responder(cursor, tenant: str, ident: str, recebeu: bool) -> None:
    """A resposta do cliente, pelo *trigger* que abre o caso. A janela da conversa mede-se no `test_entrega_schema.py`."""
    factories.contexto(cursor, tenant)
    cursor.execute("ALTER TABLE platform.order_deliveries DISABLE TRIGGER USER")
    cursor.execute("ALTER TABLE platform.order_deliveries ENABLE TRIGGER order_deliveries_nao_recebeu")
    cursor.execute("UPDATE platform.order_deliveries SET recebeu = %s, respondeu_at = now() WHERE tenant_id = %s AND order_id = %s",
                   (recebeu, tenant, ident))
    cursor.execute("ALTER TABLE platform.order_deliveries ENABLE TRIGGER USER")


class TestPorEntregar(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.c = self.ligar("admin").cursor()
        self.loja = self.nova_loja()

    def nova_loja(self) -> str:
        loja = factories.tenant(self.c)
        factories.confianca(self.c, loja)
        self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = %s WHERE tenant_id = %s", (LIMITE, loja))
        return loja

    def um(self, sql: str, *valores):
        self.c.execute(sql, valores)
        return self.c.fetchone()

    def lido(self, loja: str | None = None) -> tuple[int, int, bool, int]:
        """(preso, por pagar, parada, quantas dizem que nao), como a aplicacao o le."""
        factories.contexto(self.c, loja or self.loja)
        self.c.execute("SET LOCAL ROLE kamba_app")
        try:
            return tuple(self.um("SELECT preso_minor, por_pagar_minor, parado, jsonb_array_length(nao_recebidas) FROM platform.por_entregar(NULL)"))
        finally:
            self.c.execute("RESET ROLE")

    def cabe(self, minor: int, excepto: str | None = None, contacto: str | None = None) -> str:
        factories.contexto(self.c, self.loja)
        self.c.execute("SET LOCAL ROLE kamba_app")
        try:
            return self.um(CABE, minor, excepto, contacto, True)[0]
        finally:
            self.c.execute("RESET ROLE")

    def caso(self, ident: str) -> str:
        linha = self.um("SELECT id::text FROM platform.review_case WHERE motivo_codigo = %s", f"nao_recebeu:{ident}")
        self.assertIsNotNone(linha)
        return linha[0]

    def decide(self, ident: str, resposta: str) -> str:
        """A resposta de uma pessoa da KAMBA, pela funcao da consola."""
        caso = self.caso(ident)
        self.c.execute("UPDATE platform.review_case SET estado = 'aberto', fila_at = now() WHERE id = %s", (caso,))
        versao = self.um("SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = %s", caso)[0]
        factories.contexto(self.c, self.loja)
        return self.um("SELECT platform.revisao_caso_responder(%s, %s, 'falei com os dois hoje', 'ana', %s)", caso, resposta, versao)[0]

    def test_um_so_cliente_nao_enche_a_loja_sem_pagar(self) -> None:
        cliente, outro = factories.contacto(self.c, self.loja), factories.contacto(self.c, self.loja)
        por_pagar = encomenda(self.c, self.loja, "aguarda_pagamento", total=3_000_000, contacto=cliente)
        self.assertEqual(self.cabe(TECTO - 3_000_000, contacto=cliente), "cabe")
        self.assertEqual(self.cabe(TECTO - 3_000_000 + 1, contacto=cliente), "acima_do_cliente")
        self.assertEqual(self.cabe(TECTO, contacto=outro), "cabe")
        # A propria nao conta duas vezes, e o cliente dela le-se dela: a cobranca e a troca do meio so dizem a encomenda.
        self.assertEqual(self.cabe(TECTO, por_pagar), "cabe")
        # Paga ou a pagar ao receber, nao conta para o cliente.
        encomenda(self.c, self.loja, "paga", total=TECTO, contacto=outro)
        em_dinheiro = encomenda(self.c, self.loja, "aguarda_pagamento", "numerario_entrega", total=3_000_000, contacto=outro)
        self.assertEqual(self.cabe(TECTO, contacto=outro), "cabe")
        segunda = encomenda(self.c, self.loja, "pendente_confirmacao", total=3_000_000, contacto=outro)
        self.assertEqual(self.cabe(3_000_000, em_dinheiro), "acima_do_cliente")
        self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = NULL WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(self.cabe(TECTO, segunda), "cabe")

    # ------------------------------------------------------------- o que conta

    def test_o_que_conta_em_cada_estado(self) -> None:
        nada, preso, por_pagar = (0, 0), (1_000_000, 0), (0, 1_000_000)
        for como, esperado in (
            ({"estado": "criada"}, por_pagar),
            ({"estado": "aguarda_pagamento", "meio": None}, por_pagar),
            ({"estado": "pendente_confirmacao", "meio": "multicaixa_express"}, por_pagar),
            ({"estado": "aguarda_pagamento", "meio": "numerario_entrega"}, nada),
            ({"estado": "paga"}, preso),
            ({"estado": "em_entrega"}, preso),
            ({"estado": "entrega_falhada"}, preso),
            ({"estado": "paga", "meio": "numerario_loja"}, nada),
            ({"estado": "expirada"}, nada),
            ({"estado": "entregue"}, preso),
            ({"estado": "entregue", "ha": "71 hours"}, preso),
            ({"estado": "entregue", "ha": "73 hours"}, nada),
            ({"estado": "entregue", "por": "cliente"}, nada),
            ({"estado": "entregue", "recebeu": True}, nada),
            ({"estado": "entregue", "meio": "numerario_entrega"}, nada),
            ({"estado": "entregue", "recebeu": False}, preso),
            ({"estado": "entregue", "recebeu": False, "ha": "40 days"}, preso),
            ({"estado": "entregue", "recebeu": False, "meio": "numerario_entrega"}, preso),
            ({"estado": "entregue", "recebeu": False, "meio": "numerario_entrega", "paga": False}, nada),
            ({"estado": "em_disputa"}, preso),
            ({"estado": "reembolso_pendente", "ha": "40 days"}, preso),
            ({"estado": "reembolsada"}, nada),
        ):
            with self.subTest(como=como):
                self.c.execute("SAVEPOINT caso")
                encomenda(self.c, self.loja, **como)
                self.assertEqual(self.lido()[:2], esperado)
                self.c.execute("ROLLBACK TO SAVEPOINT caso")

    def test_sem_meio_escolhido_vale_o_da_ultima_cobranca(self) -> None:
        ident = encomenda(self.c, self.loja, estado="aguarda_pagamento", meio=None)
        for tentativa, metodo, esperado in ((1, "manual", 1_000_000), (2, "cod", 0)):
            self.cobrar(ident, metodo, tentativa)
            self.c.execute("ALTER TABLE platform.payment_charges DISABLE TRIGGER USER")
            self.c.execute("UPDATE platform.payment_charges SET estado = 'cancelada' WHERE order_id = %s", (ident,))
            self.c.execute("ALTER TABLE platform.payment_charges ENABLE TRIGGER USER")
            self.assertEqual(self.lido()[1], esperado, metodo)

    def test_quem_mudou_para_numerario_e_pagou_a_referencia_antiga_conta(self) -> None:
        """O meio fica o escolhido por ultimo; o dinheiro entrou pela referencia, antes da entrega."""
        ident = encomenda(self.c, self.loja, meio="numerario_entrega")
        self.assertEqual(self.lido()[0], 0)
        for metodo, esperado in (("manual", 1_000_000), ("cod", 0)):
            self.cobrar(ident, metodo, 1 if metodo == "manual" else 2)
            self.c.execute("ALTER TABLE platform.payment_charges DISABLE TRIGGER USER")
            self.c.execute("UPDATE platform.payment_charges SET estado = 'paga' WHERE order_id = %s AND metodo = %s", (ident, metodo))
            self.c.execute("ALTER TABLE platform.payment_charges ENABLE TRIGGER USER")
            self.assertEqual(self.lido()[0], esperado, metodo)

    def test_o_dinheiro_que_entrou_a_mais_conta_ate_se_decidir(self) -> None:
        ident = encomenda(self.c, self.loja, estado="expirada")
        self.c.execute(
            "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor) "
            "VALUES (%s, %s, 'pagamento_apos_cancelamento', 700000), (%s, %s, 'correccao_da_loja', 5)", (self.loja, ident) * 2)
        self.assertEqual(self.lido()[0], 700_000)
        self.c.execute("UPDATE platform.refund_cases SET estado = 'concluido', fechado_at = now() WHERE order_id = %s", (ident,))
        self.assertEqual(self.lido()[0], 0)

    def test_uma_loja_nao_conta_o_que_e_de_outra(self) -> None:
        outra = self.nova_loja()
        encomenda(self.c, outra, recebeu=None)
        encomenda(self.c, outra, estado="entregue", recebeu=False)
        self.assertEqual(self.lido(), (0, 0, False, 0))
        self.assertEqual(self.lido(outra), (2_000_000, 0, False, 1))

    # ------------------------------------------------------------- o que cabe

    def test_cabe_ate_ao_limite_e_nem_mais_um_centimo(self) -> None:
        for _ in range(4):
            encomenda(self.c, self.loja, total=TECTO)
        ultima = encomenda(self.c, self.loja, estado="aguarda_pagamento", total=3_000_000)
        self.assertEqual([self.cabe(v) for v in (2_000_000, 2_000_001)], ["cabe", "acima_do_limite"])
        # A propria nao conta duas vezes.
        self.assertEqual(self.cabe(TECTO, ultima), "cabe")
        self.assertEqual(self.cabe(TECTO + 1), "acima_do_tecto")

    def test_com_a_regra_desligada_so_vale_o_tecto(self) -> None:
        self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = NULL WHERE tenant_id = %s", (self.loja,))
        for _ in range(6):
            encomenda(self.c, self.loja, total=TECTO)
        self.assertEqual([self.cabe(v) for v in (TECTO, TECTO + 1)], ["cabe", "acima_do_tecto"])

    def test_sem_nivel_ou_sem_loja_nao_cabe(self) -> None:
        self.c.execute("SELECT set_config('app.tenant_id', '', true)")
        self.assertEqual(self.um(CABE, 1, None, None, True)[0], "sem_nivel")
        factories.contexto(self.c, factories.tenant(self.c))
        self.assertEqual(self.um(CABE, 1, None, None, True)[0], "sem_nivel")

    def test_o_limite_nao_e_menor_do_que_uma_encomenda(self) -> None:
        with self.assertRaises(pg8000.dbapi.DatabaseError) as erro:
            self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = tecto_pedido_minor - 1 WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)

    # ------------------------------------------------------------- a cobranca

    def cobrar(self, ident: str, metodo: str = "manual", tentativa: int = 1, estado: str = "iniciada") -> None:
        conta = self.um("SELECT id::text FROM platform.payment_accounts WHERE tenant_id = %s", self.loja)
        if conta is None:
            conta = self.um("INSERT INTO platform.payment_accounts (tenant_id, provider, beneficiary_kind, estado, webhook_token) "
                            "VALUES (%s, 'fakeprovider', 'pme', 'ativo', decode(md5(random()::text) || md5(random()::text), 'hex')) "
                            "RETURNING id::text", self.loja)
        factories.contexto(self.c, self.loja)
        self.c.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, amount_minor, valid_until, tentativa, estado) "
            "SELECT tenant_id, id, %s, 'fakeprovider', %s, total_minor, now() + interval '1 day', %s, %s FROM platform.orders_mirror WHERE id = %s",
            (conta[0], metodo, tentativa, estado, ident))

    def recusada(self, ident: str, metodo: str = "manual") -> bool:
        self.c.execute("SAVEPOINT cobranca")
        try:
            self.cobrar(ident, metodo)
            return False
        except pg8000.dbapi.DatabaseError as erro:
            self.assertEqual(sqlstate(erro), VIOLACAO_DE_CHECK, str(erro))
            return True
        finally:
            self.c.execute("ROLLBACK TO SAVEPOINT cobranca")

    def test_a_cobranca_de_quem_paga_antes_tem_de_caber(self) -> None:
        for _ in range(4):
            encomenda(self.c, self.loja, total=TECTO)
        cabe = encomenda(self.c, self.loja, estado="criada", total=TECTO)
        self.assertFalse(self.recusada(cabe))
        encomenda(self.c, self.loja, total=1)
        self.assertTrue(self.recusada(cabe))

    def test_pagar_ao_receber_nao_leva_o_tecto_nem_o_limite(self) -> None:
        for _ in range(5):
            encomenda(self.c, self.loja, total=TECTO)
        grande = encomenda(self.c, self.loja, estado="criada", meio="numerario_entrega", total=4 * TECTO)
        self.assertFalse(self.recusada(grande, "cod"))
        self.assertTrue(self.recusada(grande, "manual"))
        # Com a regra desligada, o tecto volta a valer para os dois.
        self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = NULL WHERE tenant_id = %s", (self.loja,))
        self.assertTrue(self.recusada(grande, "cod"))

    # ------------------------------------------------------------- as queixas

    def test_duas_pessoas_param_a_loja_e_a_mesma_pessoa_nao(self) -> None:
        primeira = encomenda(self.c, self.loja, estado="entregue", recebeu=False)
        contacto = self.um("SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", primeira)[0]
        encomenda(self.c, self.loja, estado="entregue", recebeu=False, contacto=contacto)
        outra_ficha = factories.contacto(self.c, self.loja)
        factories.fundir_contacto(self.c, self.loja, outra_ficha, contacto)
        encomenda(self.c, self.loja, estado="entregue", recebeu=False, contacto=outra_ficha)
        self.assertEqual((self.lido()[2:], self.cabe(1)), ((False, 3), "cabe"))
        segunda = encomenda(self.c, self.loja, estado="entregue", recebeu=False)
        self.assertEqual((self.lido()[2:], self.cabe(1)), ((True, 4), "parado"))
        responder(self.c, self.loja, segunda, True)
        self.assertEqual(self.cabe(1), "cabe")

    def test_a_loja_nao_se_livra_da_queixa_ao_corrigir_a_entrega(self) -> None:
        idents = [encomenda(self.c, self.loja, estado="entregue", recebeu=False) for _ in range(2)]
        self.c.execute("ALTER TABLE platform.order_deliveries DISABLE TRIGGER USER")
        self.c.execute("UPDATE platform.order_deliveries SET recebeu = NULL, respondeu_at = NULL WHERE order_id = %s", (idents[0],))
        self.c.execute("ALTER TABLE platform.order_deliveries ENABLE TRIGGER USER")
        self.assertEqual(self.cabe(1), "parado")

    def test_a_kamba_diz_que_a_loja_entregou(self) -> None:
        idents = [encomenda(self.c, self.loja, estado="entregue", recebeu=False) for _ in range(2)]
        self.assertEqual(self.decide(idents[0], "loja_entregou"), "entrega_aceite")
        self.assertEqual(self.lido(), (1_000_000, 0, False, 1))

    def test_a_kamba_diz_que_nao_entregou_e_a_loja_fica_parada_ate_devolver(self) -> None:
        idents = [encomenda(self.c, self.loja, estado="entregue", recebeu=False) for _ in range(2)]
        for ident in idents:
            self.assertEqual(self.decide(ident, "nao_entregou"), "entrega_por_provar")
        self.assertEqual(self.lido(), (2_000_000, 0, True, 2))
        self.c.execute("ALTER TABLE platform.orders_mirror DISABLE TRIGGER USER")
        self.c.execute("UPDATE platform.orders_mirror SET estado = 'reembolsada' WHERE id = %s", (idents[0],))
        self.c.execute("ALTER TABLE platform.orders_mirror ENABLE TRIGGER USER")
        self.assertEqual(self.lido(), (1_000_000, 0, False, 1))

    def test_um_caso_por_encomenda_e_a_consola_ve_o(self) -> None:
        ident = encomenda(self.c, self.loja, estado="entregue", recebeu=False)
        caso = self.caso(ident)
        responder(self.c, self.loja, ident, True)
        self.assertEqual(self.um("SELECT especie, parado FROM platform.v_casos_por_ver WHERE caso_id = %s", caso), ["recebeu_depois", False])
        responder(self.c, self.loja, ident, False)
        self.assertEqual(self.um("SELECT count(*) FROM platform.review_case WHERE tenant_id = %s", self.loja)[0], 1)
        self.c.execute("UPDATE platform.review_case SET estado = 'aberto', fila_at = now() WHERE id = %s", (caso,))
        linhas = self.um("SELECT platform.breakglass_ler('casos', '')")[0]
        [linha] = [x for x in linhas if x["id"] == caso]
        self.assertEqual((linha["especie"], linha["entrega"]["minor"], linha["entrega"]["loja"]),
                         ("nao_recebeu", 1_000_000, {"preso": 1_000_000, "limite": LIMITE, "parada": False}))
        self.assertFalse({"contacto", "contact_id", "nome_do_cliente", "telefone"} & set(linha["entrega"]))
        responder(self.c, self.loja, ident, True)
        self.assertNotIn(caso, [x["id"] for x in self.um("SELECT platform.breakglass_ler('casos', '')")[0] or []])

    def test_sem_pagamento_nao_ha_caso_e_abre_se_quando_o_dinheiro_se_regista(self) -> None:
        ident = encomenda(self.c, self.loja, estado="entregue", recebeu=False, meio="numerario_entrega", paga=False)
        casos = "SELECT count(*) FROM platform.review_case WHERE tenant_id = %s"
        self.assertEqual((self.um(casos, self.loja)[0], self.lido()), (0, (0, 0, False, 0)))
        outra = encomenda(self.c, self.loja, estado="entregue", recebeu=True, meio="numerario_entrega", paga=False)
        factories.contexto(self.c, self.loja)
        self.c.execute("ALTER TABLE platform.orders_mirror DISABLE TRIGGER USER")
        self.c.execute("ALTER TABLE platform.orders_mirror ENABLE TRIGGER orders_mirror_paga_sem_receber")
        self.c.execute("UPDATE platform.orders_mirror SET paga_at = now(), paga_via = 'manual_auditado' WHERE id IN (%s, %s)", (ident, outra))
        self.c.execute("ALTER TABLE platform.orders_mirror ENABLE TRIGGER USER")
        self.caso(ident)
        self.assertEqual((self.um(casos, self.loja)[0], self.lido()), (1, (1_000_000, 0, False, 1)))

    def test_o_que_se_assinou_vale_mesmo_que_a_loja_receba_outra_encomenda(self) -> None:
        ident = encomenda(self.c, self.loja, estado="entregue", recebeu=False)
        caso = self.caso(ident)
        self.c.execute("UPDATE platform.review_case SET estado = 'aberto', fila_at = now() WHERE id = %s", (caso,))

        def vista() -> str:
            [linha] = [x for x in self.um("SELECT platform.gestao_com_vista('casos')")[0] if x["id"] == caso]
            return linha["vista"]

        antes = vista()
        encomenda(self.c, self.loja)
        self.assertEqual(vista(), antes)
        # O que mudou nesta encomenda, sim, tem de se ler outra vez.
        self.c.execute("ALTER TABLE platform.orders_mirror DISABLE TRIGGER USER")
        self.c.execute("UPDATE platform.orders_mirror SET estado = 'reembolsada' WHERE id = %s", (ident,))
        self.c.execute("ALTER TABLE platform.orders_mirror ENABLE TRIGGER USER")
        self.assertNotEqual(vista(), antes)

    def test_uma_resposta_de_outra_especie_nao_serve(self) -> None:
        ident = encomenda(self.c, self.loja, estado="entregue", recebeu=False)
        self.assertEqual(self.decide(ident, "suspender"), "caso_de_outra_especie")

    def test_cada_mudanca_do_limite_fica_na_auditoria(self) -> None:
        def resumo() -> bytes:
            return self.um("SELECT payload_hash FROM platform.audit_log WHERE tenant_id = %s AND action = 'trust.tecto' "
                           "ORDER BY id DESC LIMIT 1", self.loja)[0]
        antes = resumo()
        self.c.execute("UPDATE platform.trust_level SET por_entregar_max_minor = %s WHERE tenant_id = %s", (LIMITE + 1, self.loja))
        self.assertNotEqual(antes, resumo())


class TestDowngrade(ComBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        exigir_base_descartavel()
        cls.addClassCleanup(em_head)

    def desce_com_uma_queixa_retirada(self, c) -> None:
        """O cliente disse que nao e depois que sim: ninguem tem como fechar esse caso, e nao pode prender a descida."""
        loja = factories.tenant(c)
        c.execute("SELECT set_config('app.tenant_id', %s, false)", (loja,))
        ident = encomenda(c, loja, estado="entregue")
        try:
            # O `responder` poe a loja so na transaccao, e aqui cada instrucao e a sua.
            c.execute("INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, estado, "
                      "sla_alerta_at, sla_due_at) VALUES ('trust', %s, %s, 'ensaio', 'nao_foi_possivel_validar', "
                      "'em_triagem_automatica', now(), now())", (loja, f"nao_recebeu:{ident}"))
            responder(c, loja, ident, True)
            r = alembic("downgrade", ANTES)
            self.assertEqual(r.returncode, 0, r.stderr[-600:])
        finally:
            alembic_ok("upgrade", "head")
            tabelas = ("review_case", "order_delivery_log", "order_deliveries", "order_preparation_log", "order_preparations", "orders_mirror", "contacts")
            for tabela in tabelas:
                c.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
                c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (loja,))
                c.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (loja,))
            c.execute("SELECT set_config('app.tenant_id', '', false)")

    def test_desce_e_volta_a_subir_e_recusa_com_um_caso_aberto(self) -> None:
        import ligacao
        with ligacao.ligar("admin") as conexao:
            conexao.autocommit = True
            c = conexao.cursor()
            loja = factories.tenant(c)
            c.execute("INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, estado, sla_alerta_at, "
                      "sla_due_at) VALUES ('trust', %s, %s, 'ensaio', 'nao_foi_possivel_validar', 'em_triagem_automatica', now(), now())",
                      (loja, f"nao_recebeu:{uuid.uuid4()}"))
            try:
                r = alembic("downgrade", ANTES)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("recusado", r.stdout + r.stderr)
            finally:
                c.execute("ALTER TABLE platform.review_case DISABLE TRIGGER USER")
                c.execute("DELETE FROM platform.review_case WHERE tenant_id = %s", (loja,))
                c.execute("ALTER TABLE platform.review_case ENABLE TRIGGER USER")
                c.execute("DELETE FROM platform.tenants WHERE id = %s", (loja,))
            self.desce_com_uma_queixa_retirada(c)
            c.execute("SELECT pg_get_functiondef('platform.revisao_caso_responder(uuid, text, text, text, text)'::regprocedure), "
                      "pg_get_viewdef('platform.v_casos_por_ver'::regclass), pg_get_functiondef('platform.payment_charge_dentro_do_tecto()'::regprocedure)")
            antes = c.fetchone()
            alembic_ok("downgrade", ANTES)
            c.execute("SELECT count(*) FROM information_schema.columns WHERE column_name = 'por_entregar_max_minor'")
            self.assertEqual(c.fetchone()[0], 0)
            alembic_ok("upgrade", "head")
            c.execute("SELECT pg_get_functiondef('platform.revisao_caso_responder(uuid, text, text, text, text)'::regprocedure), "
                      "pg_get_viewdef('platform.v_casos_por_ver'::regclass), pg_get_functiondef('platform.payment_charge_dentro_do_tecto()'::regprocedure)")
            self.assertEqual(c.fetchone(), antes)
