"""A mensalidade na consola: quem viu o dinheiro, o acordo, o modulo, o aviso dito de viva voz e a conta (KAM-534, `0208`).

O que corre sozinho mede-se em `packages/core-ts/tests_bd/regua.bd.test.ts`. Aqui, o que uma pessoa faz: a consola, as
funcoes da base, os papeis e o rasto.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import re
import uuid

from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, alembic, alembic_ok
from tests.portao import bg, na_base, na_consola
from tests_pagamentos.test_subscricao_e_billing import PRECO, RAIZ, ComBilling, iban_de_ensaio

MOTIVO = "transferencia do dia 3, em nome da loja"
[REVISAO] = (RAIZ / "db" / "migrations" / "versions").glob("*_mensalidade_da_loja.py")
[REVISAO_JA_TRANSFERI] = (RAIZ / "db" / "migrations" / "versions").glob("*_ja_transferi.py")


class ComMensalidade(ComBilling):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._largar_contas)

    def _largar_contas(self) -> None:
        self.semente.execute("DELETE FROM platform.billing_account_changes")

    def rasto(self, entidade: str) -> list[tuple]:
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log WHERE tenant_id = %s AND entity = %s "
            "ORDER BY id", (self.tenant, entidade))
        return [tuple(x) for x in self.semente.fetchall()]

    def itens(self) -> list[tuple]:
        self.semente.execute(
            "SELECT id::text, tipo, modulo, valor_minor, valido_ate IS NOT NULL AND valido_ate <= valido_de, criado_por, acabado_por "
            "FROM platform.subscription_items WHERE tenant_id = %s ORDER BY criado_at, id", (self.tenant,))
        return [tuple(x) for x in self.semente.fetchall()]


class TestAprovarUmMes(ComMensalidade):
    def aprovar(self, quem: str, cobranca: str, valor: str = "10000") -> tuple[int, str]:
        return na_consola(quem, f"aprovar-mes {cobranca}", valor, MOTIVO)

    def test_duas_pessoas_veem_o_dinheiro_e_so_entao_o_mes_fica_por_dar_como_pago(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        codigo, texto = na_consola("ana", "mensalidades")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (self.tenant, cobranca, "POR PAGAR", "10 000 Kz"):
            self.assertIn(pedaco, texto)

        for quem, valor, codigo, dito in (
            ("ana", "9999", 1, "nao e o deste mes"),
            ("ana", "10000", 0, "Falta outra pessoa"),
            ("ana", "10000", 1, "nao conta duas vezes"),
            ("rui", "10 000", 0, "aprovado por duas pessoas"),
        ):
            with self.subTest(quem=quem, valor=valor):
                saiu = self.aprovar(quem, cobranca, valor)
                self.assertEqual((saiu[0], dito in saiu[1]), (codigo, True), saiu[1])
        self.assertIn("ja aprovou: ana, rui", na_consola("ana", "mensalidades")[1])
        # A consola nao escreve no ledger: quem da o mes por pago e o servico de pagamentos.
        self.assertEqual(self.estado_da_cobranca(cobranca), "emitida")
        self.assertEqual(
            self.rasto("billing_ops_approvals"),
            [("staff", quem, "payment.manual_confirm", cobranca) for quem in ("ana", "rui")])
        self.semente.execute(
            "SELECT count(DISTINCT actor_id), min(valor_minor) FROM platform.billing_ops_approvals WHERE charge_id = %s", (cobranca,))
        self.assertEqual(tuple(self.semente.fetchone()), (2, PRECO))

    def test_um_mes_pago_ou_de_outra_loja_nao_se_aprova(self) -> None:
        ciclo = self.abrir()
        cobranca = self.cobranca_do_ciclo(ciclo)
        aprovar = "SELECT platform.mensalidade_aprovar(%s, %s, %s, %s, %s)"
        outra = self.criar_tenant()
        self.assertEqual(na_base(outra, aprovar, outra, cobranca, PRECO, MOTIVO, "ana"), "mensalidade_desconhecida")
        self.appendar(self.pay, cobranca, self.conta, "pagamento_confirmado", p_valor_minor=PRECO,
                      p_provider_event_id=f"evt-{uuid.uuid4()}")
        self.confirmar(self.pay, self.tenant)
        self.assertEqual(na_base(self.tenant, aprovar, self.tenant, cobranca, PRECO, MOTIVO, "ana"), "mensalidade_ja_paga")
        # E a consola ja nem a encontra.
        saiu = self.aprovar("ana", cobranca)
        self.assertEqual((saiu[0], "nenhum mes por pagar" in saiu[1]), (1, True), saiu[1])

    def test_o_que_a_base_recusa(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        for motivo, quem in (("ok", "ana"), (None, "ana"), ("x" * 301, "ana"), ("liguei ao 9 2 3 4 5 6 7 8 9", "ana"),
                             (MOTIVO, None), (MOTIVO, "Ana Maria")):
            with self.subTest(motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(self.tenant, "SELECT platform.mensalidade_aprovar(%s, %s, %s, %s, %s)",
                        self.tenant, cobranca, PRECO, motivo, quem)
        self.assertEqual(self.rasto("billing_ops_approvals"), [])


class TestOQueALojaPagaPorCima(ComMensalidade):
    def test_um_acordo_soma_se_a_base_e_o_novo_substitui_o_anterior(self) -> None:
        codigo, texto = na_consola("ana", f"acordo {self.tenant} 3000", "12000", "acordo de ensaio com a loja", "sim")
        self.assertEqual((codigo, "nao passa a pagar o total" in texto), (1, True), texto)
        self.assertEqual(self.itens(), [], "o total que nao bate nao deixa nada")
        codigo, texto = na_consola("ana", f"acordo {self.tenant} 3000", "13 000", "acordo de ensaio com a loja", "sim")
        self.assertEqual(codigo, 0, texto)
        codigo, texto = na_consola("rui", f"acordo {self.tenant} 5000", "15000", "acordo novo com a loja", "sim")
        self.assertEqual(codigo, 0, texto)
        velho, novo = self.itens()
        self.assertEqual((velho[3], velho[4], velho[5], velho[6]), (300_000, True, "ana", "rui"))
        self.assertEqual((novo[1], novo[3], novo[4], novo[5]), ("acordo", 500_000, False, "rui"))

        _, texto = na_consola("ana", "mensalidades")
        self.assertIn("15 000 Kz", texto)
        self.assertIn(f"parcela {novo[0]}  acordo de mais 5 000 Kz", texto)
        self.assertNotIn(velho[0], texto)
        codigo, texto = na_consola("ana", f"acabar-parcela {novo[0]}", "acabou o acordo de ensaio")
        self.assertEqual(codigo, 0, texto)
        self.assertEqual(na_consola("ana", f"acabar-parcela {novo[0]}", "acabou o acordo de ensaio")[0], 1)
        self.assertEqual([x[2] for x in self.rasto("subscription_items")], ["price.update"] * 3)

    def test_antes_de_gravar_ve_se_o_total_de_antes_e_o_novo(self) -> None:
        codigo, texto = na_consola("ana", f"acordo {self.tenant} 30000", "40000", "acordo de ensaio com a loja", "nao")
        self.assertEqual(codigo, 1, texto)
        for pedaco in ("antes: 10 000 Kz", "com isto: 40 000 Kz", "nada mudou"):
            self.assertIn(pedaco, texto)
        self.assertEqual(self.itens(), [])

    def test_a_descida_recusa_se_com_um_acordo_gravado(self) -> None:
        self.assertEqual(
            na_consola("ana", f"acordo {self.tenant} 3000", "13000", "acordo de ensaio com a loja", "sim")[0], 0)
        self.addCleanup(alembic_ok, "upgrade", "head")
        desceu = alembic("downgrade", REVISAO.name.split("_")[0] + "-1")
        self.assertNotEqual(desceu.returncode, 0)
        self.assertIn("downgrade da mensalidade recusado", desceu.stdout + desceu.stderr)

    def test_um_modulo_com_o_preco_acabado_nao_se_liga(self) -> None:
        modulo = f"ensaio{uuid.uuid4().hex[:8]}"
        self.publicar_preco(f"modulo_{modulo}", 500_000, "2026-01-01")
        self.semente.execute("UPDATE platform.price_book SET valido_ate = '2026-06-01' WHERE plano = %s", (f"modulo_{modulo}",))
        codigo, texto = na_consola("ana", f"modulo {self.tenant} {modulo}", "10000", "modulo de ensaio", "sim")
        self.assertEqual((codigo, "nao tem preco decidido" in texto), (1, True), texto)

    def test_ninguem_paga_menos_do_que_a_base(self) -> None:
        for valor in (0, -1, None):
            self.assertEqual(
                na_base(self.tenant, "SELECT platform.mensalidade_acrescentar(%s, NULL, %s, NULL, %s, 'um motivo', 'ana')",
                        self.tenant, valor, PRECO), "mensalidade_so_para_cima")
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.admin,
            "INSERT INTO platform.subscription_items (tenant_id, tipo, valor_minor, valido_de, motivo, criado_por) "
            "VALUES (%s, 'acordo', -1, '2027-01-01', 'um motivo', 'ana')", (self.tenant,))

    def test_um_modulo_so_se_liga_com_preco_decidido(self) -> None:
        modulo = f"ensaio{uuid.uuid4().hex[:8]}"
        for qual, dito in (("servicos", "ainda nao se vendem"), ("vendedor", "ainda nao se vendem"), (modulo, "nao tem preco decidido")):
            with self.subTest(modulo=qual):
                codigo, texto = na_consola("ana", f"modulo {self.tenant} {qual}", "15000", "modulo de ensaio", "sim")
                self.assertEqual((codigo, dito in texto), (1, True), texto)
        self.publicar_preco(f"modulo_{modulo}", 500_000, "2026-01-01")
        codigo, texto = na_consola("ana", f"modulo {self.tenant} {modulo} 2026-01-31", "15000", "modulo de ensaio", "sim")
        self.assertEqual((codigo, "depois do primeiro mes" in texto), (1, True), texto)
        codigo, texto = na_consola("ana", f"modulo {self.tenant} {modulo}", "15000", "modulo de ensaio", "sim")
        self.assertEqual((codigo, "ligado ja" in texto), (0, True), texto)
        self.semente.execute("SELECT ativo FROM platform.entitlements WHERE tenant_id = %s AND modulo = %s", (self.tenant, modulo))
        self.assertTrue(self.semente.fetchone()[0])
        self.assertIn("ja paga este modulo", na_consola("ana", f"modulo {self.tenant} {modulo}", "20000", "modulo de ensaio", "sim")[1])

    def test_uma_loja_sem_assinatura(self) -> None:
        outra = self.criar_tenant()
        codigo, texto = na_consola("ana", f"acordo {outra} 3000", "13000", "acordo de ensaio com a loja")
        self.assertEqual((codigo, "nao tem assinatura" in texto), (1, True), texto)


class TestODonoDizQueTransferiu(ComMensalidade):
    """KAM-605: o dono declara, uma pessoa responde, e so duas dao o mes por pago (`0211`)."""

    SQL = "SELECT platform.mensalidade_declarar(%s, %s)"
    PROCUREI = "li o extracto ate dia 30/12/2026"

    def declarar(self, cobranca: str, referencia: str | None = "FT-2027/001", tenant: str | None = None) -> str:
        cursor = self.cursor_papel("app", tenant or self.tenant)
        cursor.execute(self.SQL, (cobranca, referencia))
        desfecho = cursor.fetchone()[0]
        self.confirmar(cursor, tenant or self.tenant)
        return desfecho

    def declaracoes(self) -> list[tuple]:
        self.semente.execute(
            "SELECT referencia, segura, recusado_por, motivo FROM platform.billing_payment_claims WHERE tenant_id = %s "
            "ORDER BY declarado_at", (self.tenant,))
        return [tuple(x) for x in self.semente.fetchall()]

    def recusadas_antes(self, quantas: int, dias: int, estado: str) -> None:
        """Declaracoes de outros meses que ninguem encontrou, ha tantos dias. Nascem ja no estado pedido, e por isso sem o gatilho."""
        self.semente.execute("ALTER TABLE platform.billing_cycles DISABLE TRIGGER billing_cycles_transicao")
        self.addCleanup(self.semente.execute, "ALTER TABLE platform.billing_cycles ENABLE ALWAYS TRIGGER billing_cycles_transicao")
        self.semente.execute(
            "WITH meses AS (INSERT INTO platform.billing_cycles (tenant_id, subscription_id, periodo, valor_minor, estado) "
            "  SELECT s.tenant_id, s.id, daterange((DATE '2020-01-01' + make_interval(months => i))::date, "
            "         (DATE '2020-02-01' + make_interval(months => i))::date), 1, %s "
            "    FROM platform.subscriptions s, generate_series(1, %s) i WHERE s.tenant_id = %s RETURNING id, tenant_id) "
            "INSERT INTO platform.billing_payment_claims "
            "  (tenant_id, billing_cycle_id, referencia, segura, declarado_at, recusado_at, recusado_por, motivo) "
            "SELECT tenant_id, id, 'TRF 001', true, now() - make_interval(days => %s), now() - make_interval(days => %s), 'ana', "
            "       'nada no extracto' FROM meses", (estado, quantas, self.tenant, dias, dias))

    def test_o_dono_declara_uma_vez_e_a_consola_mostra_o(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.assertNotIn("TRANSFERIU", na_consola("ana", "mensalidades")[1])
        self.assertEqual(self.declarar(cobranca, "  FT-2027/001 "), "declarada")
        self.assertEqual(self.declarar(cobranca, "outra 002"), "ja_declarada")
        self.assertEqual(self.declaracoes(), [("FT-2027/001", True, None, None)])
        _, texto = na_consola("ana", "mensalidades")
        self.assertIn("O DONO DIZ QUE TRANSFERIU ha 0h00m, com a referencia FT-2027/001", texto)
        self.assertNotIn("nao segura", texto)
        self.assertEqual(self.estado_da_cobranca(cobranca), "emitida", "declarar nao paga nada")

        for quem, codigo, dito in (("rui", 0, "o prazo volta a contar"), ("ana", 1, "ja lhe respondemos")):
            with self.subTest(quem=quem):
                saiu = na_consola(quem, f"nao-encontrada {cobranca}", self.PROCUREI)
                self.assertEqual((saiu[0], dito in saiu[1].lower()), (codigo, True), saiu[1])
        self.assertEqual(self.declaracoes(), [("FT-2027/001", True, "rui", self.PROCUREI)])
        self.assertIn("rui nao a encontrou", na_consola("ana", "mensalidades")[1])
        self.assertEqual([x[:3] for x in self.rasto("billing_payment_claims")], [("staff", "rui", "review.acesso")])
        # Nao se volta a declarar o mesmo mes, e se o dinheiro aparecer aprova-se na mesma.
        self.assertEqual(self.declarar(cobranca), "ja_declarada")
        self.assertEqual(na_consola("ana", f"aprovar-mes {cobranca}", "10000", MOTIVO)[0], 0)

    def test_quem_ja_viu_o_dinheiro_ganha(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.declarar(cobranca)
        self.assertEqual(na_consola("ana", f"aprovar-mes {cobranca}", "10000", MOTIVO)[0], 0)
        codigo, texto = na_consola("rui", f"nao-encontrada {cobranca}", self.PROCUREI)
        self.assertEqual((codigo, "ja houve quem visse" in texto), (1, True), texto)
        self.assertEqual(self.declaracoes(), [("FT-2027/001", True, None, None)])

    def test_o_tecto(self) -> None:
        for antes, dias, estado, segura in (
            (1, 10, "em_atraso", True), (2, 200, "em_atraso", True), (2, 10, "paga", True), (2, 10, "em_atraso", False),
        ):
            with self.subTest(antes=antes, dias=dias, estado=estado):
                self.semente.execute("DELETE FROM platform.billing_payment_claims WHERE tenant_id = %s", (self.tenant,))
                self.semente.execute("DELETE FROM platform.billing_cycles WHERE tenant_id = %s AND periodo << '[2022-01-01,)'", (self.tenant,))
                cobranca = self._cobranca if hasattr(self, "_cobranca") else self.cobranca_do_ciclo(self.abrir())
                self._cobranca = cobranca
                self.recusadas_antes(antes, dias, estado)
                self.assertEqual(self.declarar(cobranca), "declarada")
                self.assertEqual(self.declaracoes()[-1][1], segura)
        self.assertIn("Esta nao segura o assistente", na_consola("ana", "mensalidades")[1])

    def test_numa_loja_parada_nao_segura(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        self.semente.execute("UPDATE platform.subscriptions SET assistente_parado_em = now() WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.declarar(cobranca), "declarada")
        self.assertEqual(self.declaracoes(), [("FT-2027/001", False, None, None)])

    def test_o_que_a_base_recusa(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        for referencia in (None, "", "ab", "x" * 41, "<b>123</b>", iban_de_ensaio(), " ".join(re.findall("..?.?.?", iban_de_ensaio()))):
            with self.subTest(referencia=referencia):
                self.assertEqual(self.declarar(cobranca, referencia), "referencia_invalida")
        outra = self.criar_tenant()
        self.assertEqual(self.declarar(cobranca, tenant=outra), "sem_mes", "o mes de outra loja nao existe")
        self.semente.execute("UPDATE platform.billing_cycles SET estado = 'anulado' WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.declarar(cobranca), "ja_pago")
        self.assertEqual(self.declaracoes(), [])
        codigo, texto = na_consola("ana", f"nao-encontrada {cobranca}", self.PROCUREI)
        self.assertEqual((codigo, "nenhum mes por pagar" in texto), (1, True), texto)
        for motivo, quem in (("ok", "ana"), ("liguei ao 9 2 3 4 5 6 7 8 9", "ana"), (self.PROCUREI, "Ana Maria"), (self.PROCUREI, None)):
            with self.subTest(motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(self.tenant, "SELECT platform.mensalidade_nao_encontrada(%s, %s, %s, %s)", self.tenant, cobranca, motivo, quem)

    def test_a_descida_recusa_se_com_uma_declaracao(self) -> None:
        self.declarar(self.cobranca_do_ciclo(self.abrir()))
        self.addCleanup(alembic_ok, "upgrade", "head")
        desceu = alembic("downgrade", REVISAO_JA_TRANSFERI.name.split("_")[0] + "-1")
        self.assertNotEqual(desceu.returncode, 0)
        self.assertIn("ha donos que disseram ter transferido", desceu.stdout + desceu.stderr)


class TestAvisadoDeVivaVoz(ComMensalidade):
    def test_uma_pessoa_diz_que_avisou_e_so_uma_vez(self) -> None:
        ciclo = self.abrir()
        self.semente.execute(
            "INSERT INTO platform.billing_dunning_steps (tenant_id, billing_cycle_id, passo, executado_at, resultado, canal, config_versao) "
            "VALUES (%s, %s, 'pedido', now(), 'notificado', 'ops', 'v1') RETURNING id::text", (self.tenant, ciclo))
        passo = self.semente.fetchone()[0]
        self.assertIn(f"aviso {passo}  o pedido nao chegou ao dono", na_consola("ana", "mensalidades")[1])
        codigo, texto = na_consola("ana", f"avisado {passo}", "falei com o dono pelo telefone")
        self.assertEqual(codigo, 0, texto)
        self.semente.execute(
            "SELECT entregue_at IS NOT NULL, entregue_por FROM platform.billing_dunning_steps WHERE id = %s", (passo,))
        self.assertEqual(tuple(self.semente.fetchone()), (True, "ana"))
        codigo, texto = na_consola("rui", f"avisado {passo}", "falei com o dono pelo telefone")
        self.assertEqual((codigo, "nenhum aviso por entregar" in texto), (1, True), texto)

    def test_o_valor_novo_tambem_se_diz(self) -> None:
        self.abrir()
        self.assertEqual(na_consola("ana", f"acordo {self.tenant} 3000", "13000", "acordo de ensaio com a loja", "sim")[0], 0)
        self.assertIn("ainda nao sabe o valor novo", na_consola("ana", "mensalidades")[1])
        codigo, texto = na_consola("ana", f"avisado {self.tenant}", "falei com o dono pelo telefone")
        self.assertEqual(codigo, 0, texto)
        self.semente.execute("SELECT avisado_valor_minor FROM platform.subscriptions WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], PRECO + 300_000)


class TestAContaDaKamba(ComMensalidade):
    def test_uma_pessoa_propoe_e_outra_escreve_o_iban_inteiro(self) -> None:
        iban = iban_de_ensaio()
        codigo, texto = na_consola("ana", "propor-conta", "Banco de ensaio", "KAMBA de ensaio", " ".join(re.findall("..?.?.?", iban)))
        self.assertEqual(codigo, 0, texto)
        _, texto = na_consola("rui", "mensalidades")
        self.assertIn("FALTA OUTRA PESSOA", texto)
        self.assertIn(f"IBAN que acaba em {iban[-4:]}", texto)
        self.assertNotIn(iban, texto)
        [mudanca] = re.findall(r"conta ([0-9a-f-]{36})  ", texto)
        for quem, escrito, codigo, dito in (
            ("ana", iban, 1, "nao conta duas vezes"),
            ("rui", iban_de_ensaio(), 1, "nao e o que se propos"),
            ("rui", iban, 0, "em uso"),
            ("rui", iban, 1, "nenhuma conta a espera"),
        ):
            with self.subTest(quem=quem, codigo=codigo, dito=dito):
                saiu = na_consola(quem, f"confirmar-conta {mudanca}", escrito)
                self.assertEqual((saiu[0], dito in saiu[1]), (codigo, True), saiu[1])
        self.semente.execute(
            "SELECT id::text, provider, iban FROM platform.payment_accounts "
            "WHERE beneficiary_kind = 'plataforma_receita_propria' AND estado = 'ativo'")
        [(conta, provider, posto)] = self.semente.fetchall()
        self._contas_da_kamba.append(conta)
        self.assertEqual((provider, posto), ("manual", iban), "so uma conta em uso, e e esta")

    def test_um_iban_que_nao_e_de_angola_nem_chega_a_base(self) -> None:
        certo = iban_de_ensaio()
        for iban in (certo[:-1] + str((int(certo[-1]) + 1) % 10), "PT" + certo[2:], certo[:-1], ""):
            with self.subTest(iban=iban):
                codigo, texto = na_consola("ana", "propor-conta", "Banco de ensaio", "KAMBA de ensaio", iban)
                self.assertEqual(codigo, bg.SAIDA_PEDIDO_INVALIDO, texto)
                self.assertTrue(not iban or iban not in texto)
        self.semente.execute("SELECT count(*) FROM platform.billing_account_changes")
        self.assertEqual(self.semente.fetchone()[0], 0)


class TestQuemPodeOQue(ComMensalidade):
    def test_cada_desfecho_das_funcoes_tem_texto_na_consola(self) -> None:
        ditos = set(re.findall(r"(?:RETURN|THEN|ELSE) '((?:mensalidade|conta)_[a-z_]+)'",
                               REVISAO.read_text(encoding="utf-8") + REVISAO_JA_TRANSFERI.read_text(encoding="utf-8")))
        self.assertGreater(len(ditos), 20)
        self.assertEqual(ditos - set(bg.DESFECHOS), set())

    def test_uma_chave_de_nomes_nao_ve_nem_faz_nada(self) -> None:
        cobranca = self.cobranca_do_ciclo(self.abrir())
        texto = na_consola("eva", "mensalidades", f"aprovar-mes {cobranca}", "10000", MOTIVO, perfil="nomes")[1]
        self.assertNotIn(cobranca, texto)
        self.assertEqual(self.rasto("billing_ops_approvals"), [])

    def test_cada_papel_so_faz_o_seu(self) -> None:
        self.abrir()
        ler = ("SELECT platform.mensalidades_ler()", ())
        acordo = ("SELECT platform.mensalidade_acrescentar(%s, NULL, 1, NULL, 1, 'um motivo', 'ana')", (self.tenant,))
        casos = [(papel, *caso) for papel in ("app", "pay", "batch", "audit") for caso in (ler, acordo)]
        casos += [
            ("breakglass", "SELECT 1 FROM platform.subscription_items", ()),
            ("breakglass", "SELECT 1 FROM platform.billing_account_changes", ()),
            ("app", "INSERT INTO platform.subscription_items (tenant_id) VALUES (%s)", (self.tenant,)),
            ("app", "UPDATE platform.subscriptions SET cobrar_desde = NULL", ()),
            ("app", "UPDATE platform.subscriptions SET assistente_parado_em = NULL", ()),
            ("app", "DELETE FROM platform.billing_cycle_items", ()),
            ("app", "SELECT 1 FROM platform.billing_account_changes", ()),
            ("pay", "UPDATE platform.billing_cycle_items SET valor_minor = 1", ()),
            ("app", "UPDATE platform.billing_payment_claims SET segura = true", ()),
            ("app", "SELECT platform.mensalidade_declaracoes_ler()", ()),
            ("app", "SELECT platform.mensalidade_nao_encontrada(%s, %s, 'um motivo', 'ana')", (self.tenant, self.tenant)),
            ("batch", "UPDATE platform.billing_payment_claims SET recusado_at = NULL", ()),
            ("breakglass", "SELECT platform.mensalidade_declarar(%s, 'TRF 001')", (self.tenant,)),
            ("breakglass", "SELECT 1 FROM platform.billing_payment_claims", ()),
            ("batch", "UPDATE platform.billing_dunning_steps SET passo = 'pedido'", ()),
        ]
        for papel, sql, valores in casos:
            cursor = self.cursor_papel(papel, self.tenant)
            with self.subTest(papel=papel, sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, sql, valores)
