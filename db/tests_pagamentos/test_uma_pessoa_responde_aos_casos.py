"""Uma pessoa da KAMBA ve os casos que nenhuma outra lista mostra, e responde (KAM-540, revisao `0181`).

A suspensao que chega a loja, e o levantamento dela, medem-se em `packages/core-ts/tests_bd/casos.bd.test.ts`. Aqui, a
lista, a consola, a funcao da base, os papeis, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import alembic_ok
from tests.portao import bg, na_base, na_consola
from tests.test_kyc_schema import _lista_ts
from tests.test_por_entregar_schema import encomenda as entregue
from tests_pagamentos.base import ComLedger

RAIZ = Path(__file__).resolve().parents[2]
[REVISAO] = (RAIZ / "db" / "migrations" / "versions").glob("*_casos_por_ver.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
CONTRATO = RAIZ / "packages" / "core-ts" / "src" / "revisao" / "contrato.ts"

RESPONDER = "SELECT platform.revisao_caso_responder(%s, %s, %s, %s, %s)"
MOTIVO = "falei com o dono hoje"
CONTA = "sancao_suspensao:conta.x"
#: Ficticios, com os algarismos de controlo certos.
IBANS = ("AO57000000000000000011111", "AO81000000000000000022222")
CONFIRMADA = "sancao_suspensao:conta_confirmada.x"


class TestResponderAosCasos(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.lojas: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        # Os casos e as sancoes ficam na base partilhada, e outros ensaios contam-nos.
        for tabela in ("ts_signal", "payment_account_changes", "payment_charges", "order_delivery_log", "order_deliveries", "order_preparation_log", "order_preparations", "orders_mirror", "ts_sanction", "review_decision_log", "review_case", "onboarding_aviso", "onboarding_guia",
                       "channel_onboarding", "tenant_channels"):
            self.semente.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = ANY(%s::uuid[])", (self.lojas,))
            self.semente.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")

    def loja(self) -> str:
        loja = self.criar_tenant()
        self.lojas.append(loja)
        return loja

    def registo(self, loja: str, fase: str = "aguarda_es") -> str:
        """O registo que a semente ja deu a loja, na fase pedida."""
        self.semente.execute("ALTER TABLE platform.onboarding_case DISABLE TRIGGER USER")
        self.semente.execute(
            "UPDATE platform.onboarding_case SET fase = %s WHERE tenant_id = %s RETURNING id::text", (fase, loja))
        reg = self.semente.fetchone()[0]
        self.semente.execute("ALTER TABLE platform.onboarding_case ENABLE TRIGGER USER")
        return reg

    def caso(self, loja: str, tipo: str, motivo: str, estado: str = "aberto", registo_: str | None = None,
             interno: str = "ensaio") -> str:
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, "
            "motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at) VALUES (%s, %s, %s, %s, %s, "
            "'nao_foi_possivel_validar', %s, now(), now() + interval '2 days', now() + interval '3 days') RETURNING id::text",
            (tipo, loja, registo_, motivo, interno, estado))
        return self.semente.fetchone()[0]

    def preso(self, fase: str = "aguarda_es") -> tuple[str, str, str]:
        """Um dono que ligou outro numero. Devolve a loja, o registo e o caso."""
        loja = self.loja()
        reg = self.registo(loja, fase)
        self.semente.execute(
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo, phone_number_id, waba_id, "
            "numero_ligado_at) VALUES (%s, %s, 'falhado', 'numero_divergente', %s, 'waba-errada', now() - interval '1 minute')",
            (reg, loja, str(uuid.uuid4().int)[:15]))
        return loja, reg, self.caso(loja, "es_falhado", "es_falhado", registo_=reg)

    def guia(self, reg: str) -> tuple:
        self.semente.execute(
            "SELECT estado, motivo, phone_number_id IS NULL, waba_id IS NULL FROM platform.onboarding_guia "
            "WHERE onboarding_id = %s", (reg,))
        return tuple(self.semente.fetchone())

    def avisos(self, loja: str) -> list[str]:
        self.semente.execute("SELECT aviso FROM platform.onboarding_aviso WHERE tenant_id = %s", (loja,))
        return [x[0] for x in self.semente.fetchall()]

    def vista(self, loja: str) -> dict[str, tuple]:
        self.semente.execute(
            "SELECT caso_id::text, especie, parado FROM platform.v_casos_por_ver WHERE tenant_id = %s", (loja,))
        return {x[0]: (x[1], x[2]) for x in self.semente.fetchall()}

    def responde(self, loja: str, caso: str, resposta: str | None, quem: str | None, motivo: str | None = MOTIVO) -> str:
        """Pela funcao, com a versao que a lista da agora."""
        self.semente.execute("SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = %s", (caso,))
        versao = (self.semente.fetchone() or [None])[0]
        return na_base(loja, RESPONDER, caso, resposta, motivo, quem, versao)

    def estado(self, caso: str) -> tuple:
        self.semente.execute(
            "SELECT r.estado, r.efeito_pendente_at IS NOT NULL, ARRAY(SELECT l.instancia || ':' || l.decisao FROM "
            "platform.review_decision_log l WHERE l.case_id = r.id ORDER BY l.em) FROM platform.review_case r WHERE r.id = %s",
            (caso,))
        estado, pendente, decisoes = self.semente.fetchone()
        return estado, pendente, list(decisoes)

    def test_cada_tipo_de_caso_esta_numa_lista_e_so_numa(self) -> None:
        loja = self.loja()
        reg = self.registo(loja)
        aqui = {
            ("es_falhado", "es_falhado:abc", reg): "numero_divergente",
            ("es_falhado", "smoke:sem_resposta", reg): "teste_falhado",
            ("saga", "smoke:sem_inbound.abc", reg): "teste_falhado",
            ("trust", CONTA, None): "conta_por_confirmar",
            ("trust", CONFIRMADA, None): "conta_confirmada",
            ("trust", "sancao_encerramento:x", None): "outro",
            ("trust", "sancao_limitacao:x", None): "outro",
            ("auditoria", "amostra:x", reg): "outro",
            ("catalogo", "outra:x", None): "outro",
            # A lista deles ja os nao mostra: o nome mudou, e nao ha nada a responder.
            ("catalogo", "nome:que-ja-mudou", None): "adormecido",
            ("recurso", "sancao:x", None): "outro",
        }
        # O que as outras listas mostram: `documentos`, `nomes`, `limitacoes` e `por-nascer`.
        noutra = [("kyc", "k", reg), ("categoria", "k", reg), ("duplicado", "k", reg),
                  ("trust", "sancao_limitacao:entregas.x", None), ("saga", "saga:criar", reg)]
        ids = {self.caso(loja, t, m, registo_=r): e for (t, m, r), e in aqui.items()}
        fora = [self.caso(loja, t, m, registo_=r) for t, m, r in noutra]
        # Um tipo novo no contrato tem de entrar numa das duas.
        self.assertEqual({t for t, _, _ in [*aqui, *noutra]}, set(_lista_ts(CONTRATO, "TIPOS_DE_CASO")))
        self.assertEqual({c: e for c, (e, _) in self.vista(loja).items()}, ids)
        # O que sai da outra lista cai nesta: um caso passado a outra pessoa nao se perde.
        self.semente.execute("UPDATE platform.review_case SET estado = 'escalado' WHERE id = ANY(%s::uuid[])", (fora[3:],))
        self.assertEqual({c: e for c, (e, _) in self.vista(loja).items() if c in fora}, dict.fromkeys(fora[3:], "outro"))
        codigo, texto = na_consola("ana", "casos")
        self.assertEqual(codigo, 0, texto)
        # Os dois da conta leem-se num so bloco, com o id do que esta por confirmar.
        [junto] = [c for c, e in ids.items() if e == "conta_confirmada"]
        self.assertNotIn(junto, texto)
        for pedaco in (*(set(ids) - {junto}), *fora[3:], "o assistente nao respondeu", "a mensagem de teste nao chegou", "auditoria, amostra", "abra um ticket"):
            self.assertIn(pedaco, texto)
        for caso in fora[:3]:
            self.assertNotIn(caso, texto)

    def test_as_vendas_por_marcar_de_uma_loja_ja_limitada_nao_pedem_resposta(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", "sancao_limitacao:entregas.x")
        self.assertEqual(self.vista(loja), {})
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto) VALUES (%s, %s, 'limitacao', 'humana', 'x', 'actividade_limitada', md5('pessoa:ana')::uuid::text, %s, 'x')",
            (loja, f"caso:{caso}", caso))
        self.semente.execute("UPDATE platform.review_case SET fila_at = now() - interval '9 days', "
                             "sla_alerta_at = now() - interval '1 day' WHERE id = %s", (caso,))
        self.assertEqual(self.vista(loja), {caso: ("adormecido", False)})
        self.assertIn("nao ha nada a responder", na_consola("ana", "casos")[1])
        self.assertEqual(self.responde(loja, caso, "visto", "ana"), "caso_de_outra_especie")

    def test_soltar_o_numero_deixa_o_dono_ligar_outra_vez(self) -> None:
        loja, reg, caso = self.preso()
        self.assertIn("ligou um numero diferente", na_consola("ana", "casos")[1])
        codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
        self.assertEqual((codigo, "solto:" in texto), (0, True), texto)
        self.assertEqual(self.guia(reg), ("falhado", "ligacao_recusada", True, True))
        self.assertEqual((self.avisos(loja), self.vista(loja)), (["ligar_numero"], {}))
        self.assertEqual(self.estado(caso), ("decidido", False, ["primeira:aprovar"]))
        self.assertEqual(self.responde(loja, caso, "manter", "rui"), "caso_ja_respondido")
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log WHERE tenant_id = %s "
            "AND entity = 'review_case'", (loja,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("staff", "ana", "review.acesso", f"{caso}:soltar")])

    def canal(self, loja: str, numero: str, waba: str) -> None:
        self.semente.execute(
            "WITH c AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, "
            "token_ref, estado) VALUES (%s, %s, %s, 'coexistencia', 'vendedor', 'mem://ensaio/x', 'ativo') RETURNING id) "
            "INSERT INTO platform.channel_onboarding (tenant_id, channel_id, waba_id, phone_number_id, code_hash, fase) "
            "SELECT %s, id, %s, %s, sha256(convert_to(%s, 'UTF8')), 'subscrito' FROM c", (loja, waba, numero, loja, waba, numero, numero))

    def test_soltar_desliga_so_o_canal_do_numero_errado(self) -> None:
        loja, reg, caso = self.preso("activo")
        self.semente.execute("SELECT phone_number_id FROM platform.onboarding_guia WHERE onboarding_id = %s", (reg,))
        errado, outro = self.semente.fetchone()[0], str(uuid.uuid4().int)[:15]
        self.canal(loja, errado, "waba-errada")
        self.canal(loja, outro, "waba-outra")
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.semente.execute(
            "SELECT c.phone_number_id, c.estado, o.fase, o.motivo FROM platform.tenant_channels c "
            "JOIN platform.channel_onboarding o ON o.channel_id = c.id WHERE c.tenant_id = %s", (loja,))
        self.assertEqual({x[0]: tuple(x[1:]) for x in self.semente.fetchall()}, {
            errado: ("desligado", "falhado", "numero_divergente"), outro: ("ativo", "subscrito", None)})

    def test_solta_se_o_numero_em_qualquer_passo_antes_de_abrir(self) -> None:
        """A pagina deixa ligar outra vez a espera do catalogo e do teste (KAM-543): o dono e avisado como no primeiro passo."""
        for fase in ("aguarda_catalogo", "aguarda_teste"):
            with self.subTest(fase=fase):
                loja, reg, caso = self.preso(fase)
                codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
                self.assertEqual((codigo, "solto:" in texto), (0, True), texto)
                self.assertEqual(self.guia(reg), ("falhado", "ligacao_recusada", True, True))
                self.assertEqual(self.avisos(loja), ["ligar_numero"])

    def test_soltar_uma_loja_aberta_nao_escreve_o_aviso(self) -> None:
        loja, _, caso = self.preso("activo")
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.assertEqual(self.avisos(loja), [])

    def test_quem_nao_esta_num_passo_de_ligar_nao_se_solta_em_vao(self) -> None:
        loja, reg, caso = self.preso("abandonado")
        codigo, texto = na_consola("ana", "casos", f"soltar-numero {caso}", MOTIVO)
        self.assertEqual((codigo, "nao esta num passo" in texto), (1, True), texto)
        self.assertEqual((self.guia(reg)[1], self.estado(caso)), ("numero_divergente", ("aberto", False, [])))
        self.assertEqual(self.responde(loja, caso, "manter", "ana"), "numero_mantido_preso")

    def test_so_se_responde_ao_que_se_viu(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONFIRMADA, interno="uma mudanca")
        codigo, texto = na_consola("ana", f"nao-suspender {caso}", MOTIVO)
        self.assertEqual((codigo, "veja primeiro" in texto), (1, True), texto)

        def outra_mudanca(coluna: str, valor: str):
            """Entre a lista e a resposta, na mesma sessao, o lote junta outra mudanca ao caso."""
            vezes = iter(range(9))
            def gravar(*_: object) -> None:
                if next(vezes) == 1:
                    self.semente.execute(f"UPDATE platform.review_case SET {coluna} = %s WHERE id = %s", (valor, caso))
            return gravar

        for coluna, valor in (("motivo_interno", "duas mudancas"), ("evidencias", '[{"ref": "sinal:2"}]')):
            with self.subTest(coluna=coluna):
                codigo, texto = na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO, gravar=outra_mudanca(coluna, valor))
                self.assertEqual((codigo, "mudanca mais recente" in texto), (1, True), texto)
                self.assertEqual(self.estado(caso), ("aberto", False, []))
        # A consola ja recusa antes (KAM-650). A base tambem, para quem la chegue com o que leu antes.
        self.assertEqual(na_base(loja, RESPONDER, caso, "nao_suspender", MOTIVO, "ana", "a versao de antes"), "caso_mudou")
        self.assertEqual(self.estado(caso), ("aberto", False, []))
        self.assertEqual(na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO)[0], 0)

    def test_um_numero_mantido_continua_a_vista_e_solta_se_depois(self) -> None:
        loja, reg, caso = self.preso("activo")
        self.assertEqual(na_consola("ana", "casos", f"manter-numero {caso}", MOTIVO)[0], 0)
        self.assertEqual(self.guia(reg)[1], "numero_divergente")
        self.assertEqual(self.vista(loja), {caso: ("numero_preso", False)})
        self.assertEqual(self.responde(loja, caso, "manter", "ana"), "caso_de_outra_especie")
        self.assertEqual(self.responde(loja, caso, "soltar", "ana"), "numero_solto")
        self.assertEqual(self.guia(reg)[1], "ligacao_recusada")
        # Numa loja que ja abriu o SMS de «ligue o numero» nao se escreve.
        self.assertEqual((self.vista(loja), self.avisos(loja)), ({}, []))
        self.assertEqual(self.estado(caso), ("decidido_final", False, ["primeira:rejeitar", "recurso:aprovar"]))

    def test_um_numero_preso_que_volta_a_prender_se_ve_se_uma_so_vez(self) -> None:
        loja, reg, antigo = self.preso()
        self.responde(loja, antigo, "manter", "ana")
        novo = self.caso(loja, "es_falhado", "es_falhado:2", registo_=reg)
        self.assertEqual(self.vista(loja), {novo: ("numero_divergente", False)})

    def test_um_teste_falhado_so_se_marca_como_visto(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "saga", "smoke:sem_entrega")
        for outra in ("soltar", "suspender", "levantar"):
            self.assertEqual(self.responde(loja, caso, outra, "ana"), "caso_de_outra_especie")
        self.assertEqual(na_consola("ana", "casos", f"visto {caso}", MOTIVO)[0], 0)
        self.assertEqual((self.estado(caso), self.vista(loja)), (("decidido", False, ["primeira:aprovar"]), {}))

    def test_quem_nao_recebeu_mostra_a_encomenda_e_as_duas_respostas(self) -> None:
        """KAM-676: a consola diz o pedido, o valor e o que a loja tem por entregar, e nunca quem e o cliente."""
        loja = self.loja()
        casos = {}
        self.semente.execute("SELECT set_config('app.tenant_id', %s, false)", (loja,))
        self.addCleanup(self.semente.execute, "SELECT set_config('app.tenant_id', '', false)")
        for resposta in ("loja-entregou", "nao-entregou"):
            encomenda = entregue(self.semente, loja, estado="entregue", recebeu=False)
            self.semente.execute("UPDATE platform.review_case SET estado = 'aberto', fila_at = now(), sla_alerta_at = now(), sla_due_at = now() + interval '1 hour' WHERE motivo_codigo = %s "
                                 "RETURNING id::text", (f"nao_recebeu:{encomenda}",))
            casos[resposta] = self.semente.fetchone()[0]
        texto = na_consola("ana", "casos")[1]
        for trecho in ("10 000 Kz", "a loja tem 20 000 Kz, sem limite ligado por entregar", "o cliente disse que nao"):
            self.assertIn(trecho, texto)
        for resposta, desfecho in (("loja-entregou", "deixa de contar"), ("nao-entregou", "devolva no painel")):
            codigo, dito = na_consola("ana", "casos", f"{resposta} {casos[resposta]}", MOTIVO)
            self.assertEqual((codigo, desfecho in dito), (0, True), dito)
        self.assertEqual(self.vista(loja), {})

    def test_suspender_marca_o_efeito_e_levantar_e_de_outra_pessoa(self) -> None:
        loja = self.loja()
        caso, aceite = self.caso(loja, "trust", CONTA, interno="mudanca de conta"), self.caso(self.loja(), "trust", CONFIRMADA)
        self.assertIn("mudanca de conta", na_consola("ana", "casos")[1])
        self.assertEqual(na_consola("ana", "casos", f"nao-suspender {aceite}", MOTIVO)[0], 0)
        self.assertEqual(self.estado(aceite), ("decidido", False, ["primeira:aprovar"]))
        codigo, texto = na_consola("ana", "casos", f"suspender-loja {caso}", MOTIVO)
        self.assertEqual((codigo, "suspensa:" in texto), (0, True), texto)
        self.assertEqual(self.estado(caso), ("decidido", True, ["primeira:rejeitar"]))
        # Enquanto o lote a nao aplica, nao ha o que levantar, e uma que fica por aplicar da alerta.
        self.assertEqual(self.vista(loja), {caso: ("por_aplicar", False)})
        self.assertNotIn(caso, na_consola("rui", "casos")[1])
        self.assertEqual(self.responde(loja, caso, "levantar", "rui"), "caso_ja_respondido")
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto) VALUES (%s, %s, 'suspensao', 'humana', 'x', 'loja_suspensa', md5('pessoa:ana')::uuid::text, %s, 'x')",
            (loja, f"caso:{caso}", caso))
        self.semente.execute("UPDATE platform.review_case SET efeito_pendente_at = NULL WHERE id = %s", (caso,))
        self.assertEqual(self.vista(loja), {caso: ("loja_suspensa", False)})
        codigo, texto = na_consola("ana", "casos", f"levantar-suspensao {caso}", MOTIVO)
        self.assertEqual((codigo, "foste tu" in texto), (1, True), texto)
        self.assertEqual(self.responde(loja, caso, "levantar", " Ana "), "caso_da_mesma_pessoa")
        self.assertEqual(na_consola("rui", "casos", f"levantar-suspensao {caso}", MOTIVO)[0], 0)
        self.assertEqual(self.estado(caso), ("decidido_final", True, ["primeira:rejeitar", "recurso:aprovar"]))

    def mudanca(self, loja: str, dias: int, *, fonte: str | None = None, conta: tuple[str, str, str] | None = None,
                confirmada: bool = False, sms: bool = False) -> str:
        """Um sinal de ha `dias`, com o caso dele; com `conta`, o pedido que o dono confirmou na mesma transaccao."""
        for tabela in ("ts_signal", "payment_account_changes"):
            self.semente.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
        self.semente.execute(
            "INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em) VALUES (%s, %s, %s, "
            "gen_random_uuid(), %s::jsonb, date_trunc('day', now()) - %s * interval '1 day') RETURNING id::text",
            (loja, "mudanca_de_conta_confirmada" if confirmada else "mudanca_de_conta", "baixa" if confirmada else "alta",
             json.dumps({"fonte": fonte} if fonte else {}), dias))
        sinal = self.semente.fetchone()[0]
        if conta is not None:
            self.semente.execute(
                "INSERT INTO platform.payment_account_changes (tenant_id, banco, titular, iban, codigo_resumo, prazo, contact_id, "
                "aplicado_at, sms_hmac, sms_prazo) SELECT %s, %s, %s, %s, repeat('a', 64), now(), contact_id, "
                "date_trunc('day', now()) - %s * interval '1 day', CASE WHEN %s THEN repeat('b', 64) END, CASE WHEN %s THEN now() END "
                "FROM platform.contacts WHERE tenant_id = %s LIMIT 1", (loja, *conta, dias, sms, sms, loja))
            self.assertEqual(self.semente.rowcount, 1)
        for tabela in ("ts_signal", "payment_account_changes"):
            self.semente.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")
        prefixo = "sancao_suspensao:conta_confirmada." if confirmada else "sancao_suspensao:conta."
        caso = self.caso(loja, "trust", prefixo + sinal)
        self.semente.execute("UPDATE platform.review_case SET evidencias = %s::jsonb WHERE id = %s",
                             (json.dumps([{"tipo": "ts_signal", "ref": sinal}]), caso))
        return caso

    def test_seis_mudancas_da_mesma_loja_leem_se_e_aceitam_se_como_uma(self) -> None:
        loja = self.loja()
        contacto = factories.contacto(self.semente, loja)
        conta = self.criar_conta(loja, provider="manual")
        self.semente.execute("UPDATE platform.payment_accounts SET banco = 'BIC', titular = 'Outro Nome', iban = %s WHERE id = %s",
                             (IBANS[0], conta))
        self.semente.execute("UPDATE platform.tenants SET nif = '5000998877' WHERE id = %s", (loja,))
        # Uma paga desde a primeira mudanca, uma de antes, uma em numerario e uma por pagar.
        self.semente.execute("SET session_replication_role = replica")
        for dias, metodo, estado in ((3, "manual", "paga"), (30, "manual", "paga"), (3, "cod", "paga"), (None, "manual", "aguarda_cliente")):
            self.semente.execute(
                "WITH o AS (INSERT INTO platform.orders_mirror (id, tenant_id, contact_id, estado, total_minor, paga_at, intent_key, lines_snapshot) "
                "VALUES (gen_random_uuid(), %s, %s, %s, 1250000, now() - %s * interval '1 day', gen_random_uuid()::text, '[]'::jsonb) RETURNING id) "
                "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, amount_minor, estado, valid_until) "
                "SELECT %s, id, %s, 'manual', %s, 1250000, %s, now() FROM o",
                (loja, contacto, "paga" if dias else "aguarda_pagamento", dias, loja, conta, metodo, estado))
        self.semente.execute("SET session_replication_role = origin")
        casos = [self.mudanca(loja, 9, conta=("BAI", "Ana Ficticia", IBANS[0]), confirmada=True),
                 self.mudanca(loja, 5, conta=("BFA", "Ana Ficticia", IBANS[1]), confirmada=True, sms=True),
                 self.mudanca(loja, 2, conta=("BIC", "Outro Nome", IBANS[0])),
                 self.mudanca(loja, 1, fonte="nif"), self.mudanca(loja, 1, fonte="conta"), self.mudanca(loja, 1)]
        codigo, texto = na_consola("ana", "casos")
        self.assertEqual(codigo, 0, texto)
        bloco = texto[texto.index(loja):]
        self.assertEqual(texto.count(loja), 1, texto)
        for pedaco in ("URGENTE", "sao 6 casos da mesma loja", f"passou a receber em 'BAI' ...{IBANS[0][-4:]}. Confirmou-a",
                       f"de 'BAI' ...{IBANS[0][-4:]} para 'BFA' ...{IBANS[1][-4:]}, com o mesmo titular. Confirmou-a o dono, com o codigo por SMS",
                       f"para 'BIC' ...{IBANS[0][-4:]}, e o titular tambem mudou. Deram o codigo do dono, no WhatsApp dele, MAS",
                       "mudou o NIF da loja. SEM codigo do dono", "mudou a conta. SEM codigo", "mudou a conta ou o NIF. SEM codigo",
                       "1 encomenda paga por transferencia (12 500 Kz); 1 por pagar agora (12 500 Kz)", "agora: recebe em 'BIC' ..." + IBANS[0][-4:] + ", com o NIF ...8877", "se esperar: nada se suspende sozinho", "1. ligue ao dono",
                       "desta loja: nenhuma", "nao-suspender ", "suspender-loja ", "So outra pessoa a levanta"):
            self.assertIn(pedaco, bloco)
        for escondido in ("Ana Ficticia", "Outro Nome", IBANS[0], IBANS[1]):
            self.assertNotIn(escondido, texto)
        # O id que se mostra e o de uma mudanca por confirmar, e nenhum dos outros cinco aparece.
        [mostrado] = [c for c in casos if c in texto]
        self.assertIn(mostrado, casos[2:])
        codigo, texto = na_consola("ana", "casos", f"nao-suspender {mostrado}", MOTIVO)
        self.assertEqual((codigo, "6 casos aceites" in texto), (0, True), texto)
        self.assertEqual([self.estado(c) for c in casos], [("decidido", False, ["primeira:aprovar"])] * 6)
        self.assertNotIn(loja, na_consola("ana", "casos")[1])

    def test_das_instrucoes_escritas_a_mao_leem_se_os_fins_dos_numeros_e_nunca_o_texto(self) -> None:
        """Sem isto quem decide nao tem o que comparar com o que o dono diz ao telefone (KAM-688)."""
        loja = self.loja()
        conta = self.criar_conta(loja, provider="manual")
        self.mudanca(loja, 0, fonte="conta")
        ao = "AO06 0099 0000 1234 5678 9012 3"
        for instrucoes, fins, fora in (
            (f"Transfira para Ana Ficticia, {ao}\nou Express +244 999-000-111. Ate 24h, loja 12.", "numeros que acabam em ...0123, ...0111.",
             ("Ana Ficticia", "999-000", "AO06")),
            # So um espaco entre eles: liam-se como um, e o IBAN desaparecia.
            (f"IBAN {ao} 999 000 111", "numeros que acabam em ...0123, ...0111.", ()),
            ("999 000 111 999 000 222", "numeros que acabam em ...0111, ...0222.", ()),
            ("999 000 111 24h", "um numero que acaba em ...0111.", ()),
            ("999/000/111 ou 999\u00a0000\u00a0222 ou *999* *000* *333*", "numeros que acabam em ...0111, ...0222, ...0333.", ()),
            ("conta 12345678\n87654321, 00244999000444", "numeros que acabam em ...0444, ...5678, ...4321.", ()),
            (" e ".join(f"9990001{n}" for n in range(10, 22)), ", ".join(f"...01{n}" for n in range(10, 22)) + ".", ()),
            ("Pague ao balcao ate as 18h", "sem numero que se reconheca", ("balcao", "18h")),
        ):
            self.semente.execute("UPDATE platform.payment_accounts SET iban = NULL, banco = NULL, titular = NULL, manual_instrucoes = %s "
                                 "WHERE id = %s", (instrucoes, conta))
            codigo, texto = na_consola("ana", "casos")
            self.assertEqual(codigo, 0, texto)
            bloco = texto[texto.index(loja):]
            with self.subTest(instrucoes):
                self.assertIn(fins, bloco)
                for escondido in fora:
                    self.assertNotIn(escondido, bloco)

    def test_com_iban_as_instrucoes_escritas_a_mao_nao_se_comparam(self) -> None:
        """Os clientes nao as recebem: perguntar por um texto antigo suspendia uma loja honesta (KAM-688)."""
        loja = self.loja()
        conta = self.criar_conta(loja, provider="manual")
        self.semente.execute("UPDATE platform.payment_accounts SET banco = 'BIC', titular = 'Ana Ficticia', iban = %s, "
                             "manual_instrucoes = 'Express 999000222' WHERE id = %s", (IBANS[0], conta))
        self.mudanca(loja, 0, fonte="conta")
        codigo, texto = na_consola("ana", "casos")
        self.assertEqual(codigo, 0, texto)
        self.assertIn("NAO recebem enquanto houver IBAN", texto)
        self.assertNotIn("0222", texto)

    def test_a_hora_de_suspender_le_se_na_mudanca_sem_prova_e_nao_numa_provada_mais_antiga(self) -> None:
        """A consola manda suspender ao fim de 1 hora: a idade de outra mudanca parava uma loja honesta (KAM-664)."""
        loja = self.loja()
        provada, sem_prova = self.mudanca(loja, 1, fonte="conta", confirmada=True), self.mudanca(loja, 0, fonte="conta")
        for caso, minutos in ((provada, 300), (sem_prova, 10)):
            self.semente.execute("UPDATE platform.review_case SET criado_at = now() - %s * interval '1 minute' WHERE id = %s", (minutos, caso))
        texto = na_consola("ana", "casos")[1]
        self.assertRegex(texto, rf"{sem_prova}  ha 0h1[01]m  loja {loja}")

    def test_uma_mudanca_que_entra_depois_da_lista_nao_fica_aceite_com_as_outras(self) -> None:
        loja = self.loja()
        caso, vezes, novo = self.mudanca(loja, 2, fonte="conta"), iter(range(9)), []

        def gravar(*_: object) -> None:
            if next(vezes) == 1:
                novo.append(self.mudanca(loja, 0, fonte="conta"))
        codigo, texto = na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO, gravar=gravar)
        self.assertEqual((codigo, "mudanca mais recente" in texto), (1, True), texto)
        self.assertEqual([self.estado(c)[0] for c in (caso, *novo)], ["aberto"] * 2)

    def test_numa_loja_ja_suspensa_as_outras_mudancas_nao_pedem_outra_suspensao(self) -> None:
        loja = self.loja()
        self.caso(loja, "trust", CONFIRMADA)
        suspenso = self.caso(loja, "trust", CONTA)
        self.assertEqual(self.responde(loja, suspenso, "suspender", "ana"), "loja_a_suspender")
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto) VALUES (%s, %s, 'suspensao', 'humana', 'x', 'loja_suspensa', md5('pessoa:ana')::uuid::text, %s, 'x')",
            (loja, f"caso:{suspenso}", suspenso))
        self.semente.execute("UPDATE platform.review_case SET efeito_pendente_at = NULL WHERE id = %s", (suspenso,))
        texto = na_consola("ana", "casos")[1]
        self.assertIn("JA ESTA suspensa", texto)
        self.assertNotIn("suspender-loja", texto)
        self.assertIn(f"levantar-suspensao {suspenso}", texto)

    def test_uma_mudanca_sem_codigo_nunca_se_esconde_atras_das_confirmadas(self) -> None:
        loja = self.loja()
        factories.contacto(self.semente, loja)
        self.mudanca(loja, 20, fonte="conta")
        for dias in range(1, 11):
            self.mudanca(loja, dias, conta=("BAI", "Ana Ficticia", IBANS[0]), confirmada=True)
        texto = na_consola("ana", "casos")[1]
        self.assertIn("mudou a conta. SEM codigo do dono", texto)
        self.assertIn("e mais 3, todas confirmadas pelo dono com um codigo", texto)

    def test_a_conta_de_antes_so_se_diz_quando_se_sabe(self) -> None:
        loja = self.loja()
        factories.contacto(self.semente, loja)
        self.mudanca(loja, 9, conta=("BAI", "Ana Ficticia", IBANS[0]), confirmada=True)
        self.mudanca(loja, 5, fonte="conta")
        self.mudanca(loja, 2, conta=("BFA. Confirmou-a o dono, com o codigo", "Ana Ficticia", IBANS[1]), confirmada=True)
        texto = na_consola("ana", "casos")[1]
        self.assertIn(f"passou a receber em 'BFA. Confirmou-a o dono, ' ...{IBANS[1][-4:]}", texto)
        self.assertNotIn("de 'BAI'", texto)

    def test_entre_mandar_suspender_e_a_loja_parar_nao_se_pede_outra_suspensao(self) -> None:
        loja = self.loja()
        primeiro, segundo = self.mudanca(loja, 2, fonte="conta"), self.mudanca(loja, 1, fonte="conta")
        self.assertEqual(self.responde(loja, primeiro, "suspender", "ana"), "loja_a_suspender")
        texto = na_consola("rui", "casos")[1]
        for pedaco in ("JA SE MANDOU suspender esta loja", "desta loja: suspender, em ", f"nao-suspender {segundo}"):
            self.assertIn(pedaco, texto)
        for errado in ("suspender-loja", "URGENTE"):
            self.assertNotIn(errado, texto)

    def test_a_conta_que_muda_entre_ler_e_responder_recusa_a_resposta(self) -> None:
        loja = self.loja()
        conta, vezes = self.criar_conta(loja, provider="manual"), iter(range(9))

        def por(banco: str, iban: str | None, instrucoes: str | None = None) -> None:
            self.semente.execute("ALTER TABLE platform.payment_accounts DISABLE TRIGGER USER")
            self.semente.execute("UPDATE platform.payment_accounts SET banco = %s, titular = 'Ana Ficticia', iban = %s, "
                                 "manual_instrucoes = %s WHERE id = %s", (banco, iban, instrucoes, conta))
            self.semente.execute("ALTER TABLE platform.payment_accounts ENABLE TRIGGER USER")

        por("BIC", IBANS[0], "Transfira para a conta tal")
        caso = self.mudanca(loja, 2, fonte="conta")
        codigo, texto = na_consola("ana", "casos", f"nao-suspender {caso}", MOTIVO,
                                   gravar=lambda *_: por("BAI", IBANS[1]) if next(vezes) == 1 else None)
        self.assertEqual((codigo, "mudanca mais recente" in texto), (1, True), texto)
        self.assertIn("instrucoes escritas a mao", texto)
        self.assertNotIn("conta tal", texto)
        self.assertEqual(self.estado(caso)[0], "aberto")

    def test_so_a_leitura_da_consola_chama_a_que_diz_a_conta(self) -> None:
        for papel in ("app", "batch", "breakglass", "identity"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            with self.subTest(papel=papel), self.assertRaisesRegex(Exception, "42501"):
                conexao.cursor().execute("SELECT platform.caso_da_conta(gen_random_uuid())")

    def test_parado_por_entrar_na_fila_por_ver_e_por_aplicar(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONTA, "em_triagem_automatica")
        def mexer(sql: str) -> bool:
            self.semente.execute("ALTER TABLE platform.review_case DISABLE TRIGGER USER")
            self.semente.execute(f"UPDATE platform.review_case SET {sql} WHERE id = %s", (caso,))
            self.semente.execute("ALTER TABLE platform.review_case ENABLE TRIGGER USER")
            return self.vista(loja)[caso][1]
        self.assertNotIn(caso, na_consola("ana", "casos")[1])
        self.assertFalse(mexer("criado_at = now() - interval '59 minutes'"))
        self.assertTrue(mexer("criado_at = now() - interval '61 minutes'"))
        self.assertFalse(mexer("estado = 'aberto'"))
        self.assertTrue(mexer("fila_at = now() - interval '9 days', sla_alerta_at = now() - interval '1 minute'"))
        # Uma resposta por aplicar conta desde que se deu: o lote reescreve o `efeito_pendente_at` a cada tentativa.
        self.assertFalse(mexer("estado = 'decidido', efeito_pendente_at = now(), criado_at = now() - interval '59 minutes'"))
        self.assertNotIn(caso, na_consola("ana", "casos")[1])
        self.assertTrue(mexer("criado_at = now() - interval '61 minutes'"))
        self.assertIn("ainda nao chegou a loja", na_consola("ana", "casos")[1])

    def test_a_base_recusa_o_que_nao_e_uma_resposta(self) -> None:
        loja = self.loja()
        caso, alheio = self.caso(loja, "trust", CONTA), self.caso(loja, "saga", "saga:criar")
        for resposta, motivo, quem in (("aprovar", MOTIVO, "ana"), (None, MOTIVO, "ana"), ("suspender", "ok", "ana"),
                                       ("suspender", None, "ana"), ("suspender", "x" * 121, "ana"),
                                       ("suspender", MOTIVO, None), ("suspender", MOTIVO, "Ana Maria")):
            with self.subTest(resposta=resposta, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                self.responde(loja, caso, resposta, quem, motivo)
        for onde, qual in ((loja, str(uuid.uuid4())), (loja, alheio), (self.loja(), caso)):
            self.assertEqual(self.responde(onde, qual, "suspender", "ana"), "caso_desconhecido")
        self.assertEqual(self.estado(caso), ("aberto", False, []))

    def test_so_o_acesso_de_excepcao_responde_e_so_com_a_chave_de_pagamentos(self) -> None:
        loja = self.loja()
        caso = self.caso(loja, "trust", CONTA)
        for papel, sql, valores in (("app", RESPONDER, (caso, "suspender", MOTIVO, "ana", "x")),
                                    ("batch", RESPONDER, (caso, "suspender", MOTIVO, "ana", "x")),
                                    ("app", "SELECT 1 FROM platform.v_casos_por_ver", ()),
                                    ("breakglass", "SELECT 1 FROM platform.v_casos_por_ver", ())):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql, valores)
        for perfil in ("nomes", "documentos"):
            texto = na_consola("eva", "casos", f"suspender-loja {caso}", MOTIVO, perfil=perfil)[1]
            self.assertEqual(texto.count("nao e do perfil"), 2, texto)
        self.assertEqual(self.estado(caso), ("aberto", False, []))

    def test_tudo_o_que_a_base_diz_tem_texto(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'revisao_caso_responder'")
        corpo = self.semente.fetchone()[0]
        desfechos = set(re.findall(r"RETURN '([a-z_]+)'", corpo)) | set(re.findall(r"(?:THEN|ELSE) '([a-z]+_[a-z_]+)'", corpo))
        desfechos -= {"decidido_final"}
        self.assertEqual(len(desfechos), 14, desfechos)
        self.assertEqual(desfechos - set(bg.DESFECHOS), set())
        self.semente.execute("SELECT pg_get_viewdef('platform.v_casos_por_ver'::regclass) || prosrc FROM pg_proc "
                             "WHERE proname = 'especie_do_nao_recebi'")
        especies = set(re.findall(r"'([a-z_]+)'", self.semente.fetchone()[0])) & set(bg.CASOS)
        self.assertEqual(especies, set(bg.CASOS))
        self.assertEqual(set(bg.CAUSAS_DO_TESTE), set(_lista_ts(
            RAIZ / "packages" / "core-ts" / "src" / "activacao" / "contrato.ts", "CAUSAS_DO_TESTE")))

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, reg, caso = self.preso()
        self.responde(loja, caso, "soltar", "ana")
        self.semente.execute(
            "INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso) VALUES (%s, %s, 'loja_suspensa')", (reg, loja))
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.v_casos_por_ver'), to_regproc('platform.revisao_caso_responder')")
        self.assertEqual(list(self.semente.fetchone()), [None, None])
        self.assertEqual(self.avisos(loja), ["ligar_numero"])
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('limitacoes', '')")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('casos', '')")
        conexao.rollback()
        alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(caso), ("decidido", False, ["primeira:aprovar"]))
