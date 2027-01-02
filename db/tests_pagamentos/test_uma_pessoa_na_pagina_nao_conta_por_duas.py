"""As decisoes de duas pessoas na pagina dos gestores (KAM-655): a base e que conta, e soma as da consola.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.

| Propriedade | O que se mede |
|---|---|
| duas pessoas | a mesma recusada nas quatro combinacoes de pagina e consola, e a outra fecha |
| cada uma por si | a linha que vai para a pagina nao traz o motivo nem a prova da primeira |
| o valor visto | so conta o que a loja disse ter recebido, e um diferente nao aprova nem fecha |
| ao mesmo tempo | quem entrega enquanto a outra aprova espera por ela, e nao fecha a julgar que e a primeira |
| a prova do numero | uma das tres, e a que se assinou e a que fica |
| como acabou | quem aprovou primeiro le quem foi a outra, durante sete dias |
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path

import bootstrap
import pg8000.dbapi
from tests.assinar import DECIDIR, MOTIVO, NaPagina, ligar_do_porteiro, so_as_sementes
from tests.base import VIOLACAO_DE_CHECK, alembic, alembic_ok, sqlstate
from tests.portao import na_consola
from tests.test_leituras_dos_gestores import ABRIR, LINHAS, _ligar_da_pagina
from tests_pagamentos import test_retidos as retidos
from tests_pagamentos import test_suspensao_das_confirmacoes as paradas
from tests_pagamentos import test_uma_pessoa_responde_aos_casos as casos
from tests_pagamentos.base import VALOR

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_duas_pessoas_na_pagina.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
SEGREDO = "vi no extracto do BAI as nove"
LADOS = ("pagina", "consola")


class _NaLista(NaPagina):
    def setUp(self) -> None:
        super().setUp()
        self.pagina = _ligar_da_pagina(self)
        self.addCleanup(self.semente.execute, "DELETE FROM platform.gestao_leituras WHERE pessoa = 'ana'")

    def linhas(self, lista: str) -> list[dict]:
        """O que o processo da pagina recebe, com o papel dele e pelas duas portas."""
        c = self.pagina.cursor()
        c.execute(ABRIR, ("ana", lista, uuid.uuid4().hex))
        chave = str(c.fetchone()[0])
        self.pagina.commit()
        c.execute(LINHAS, (lista, chave))
        linhas = c.fetchone()[0]
        self.pagina.commit()
        return linhas

    def linha(self, lista: str, caso: str) -> dict:
        [linha] = [l for l in self.linhas(lista) if l["id"] == caso]
        return linha

    def ao_mesmo_tempo(self, lista: str, caso: str, resposta: str, **mais: object) -> list[str]:
        """`ana` e `rui` assinam o mesmo ecra sem aprovacoes. Ela entrega e ainda nao confirmou quando ele entrega."""
        dela, dele = (self.chave.assinar(self.pedido(lista, caso, resposta, pessoa=p, **mais)) for p in ("ana", "rui"))
        primeira = ligar_do_porteiro(self)
        c = primeira.cursor()
        c.execute(DECIDIR, dela)
        ditos = [c.fetchone()[0]]
        outra = threading.Thread(target=lambda: ditos.append(self.decide(*dele)))
        outra.start()
        self.esperar_pelo_trinco()
        primeira.commit()
        outra.join(20)
        return ditos

    def esperar_pelo_trinco(self) -> None:
        for _ in range(100):
            self.semente.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s AND wait_event_type = 'Lock'", (bootstrap.PAPEL_DO_PORTEIRO,))
            if self.semente.fetchone()[0]:
                return
            time.sleep(0.05)
        self.fail("a segunda nao esperou pela primeira")

    def cada_combinacao(self, lista: str, semear, aprovar, fecho: str, como: str) -> None:
        """`aprovar(lado, pessoa, caso)` devolve o desfecho na pagina, e o codigo na consola."""
        falta, feito = {"pagina": "falta_outra_pessoa", "consola": 1}, {"pagina": fecho, "consola": 0}
        for primeiro, segundo in product(LADOS, LADOS):
            with self.subTest(primeiro=primeiro, segundo=segundo):
                caso = semear()
                self.assertIsNone(self.linha(lista, caso)["aprovou"])
                self.assertEqual(aprovar(primeiro, "ana", caso), falta[primeiro])
                self.assertEqual(aprovar(segundo, "ana", caso), falta[segundo], "a mesma pessoa contou por duas")
                linha = self.linha(lista, caso)
                self.assertEqual(linha["aprovou"], "ana")
                self.assertLess(datetime.now(timezone.utc) - datetime.fromisoformat(linha["aprovou_em"]), timedelta(seconds=30))
                self.assertNotIn("BAI", json.dumps(linha))
                self.assertEqual(aprovar(segundo, "rui", caso), feito[segundo])
                linha = self.linha(lista, caso)
                self.assertEqual((linha["como"], linha["quem"]), (como, ["ana", "rui"]))
                self.assertNotIn("BAI", json.dumps(linha))


class TestLibertar(_NaLista, so_as_sementes(retidos.TestLibertar)):
    def aprovar(self, lado: str, quem: str, caso: str) -> str | int:
        if lado == "consola":
            return self.decidir("libertar", quem, caso, SEGREDO)
        self.confirmar(self.cursor, self.tenant)
        return self.na_pagina("retidos", caso, "libertar", pessoa=quem, valor_visto_minor=VALOR, motivo=SEGREDO)

    def outra(self) -> str:
        """Outro pedido da mesma loja, retido pelo mesmo limite."""
        self.confirmar(self.cursor, self.tenant)
        cobranca = self.criar_cobranca(self.tenant, self.conta, provider="manual", metodo="manual", order_id=self.criar_encomenda(self.tenant))
        self.declarar(cobranca, self.cliente, f"d:{uuid.uuid4().hex}")
        self.confirmar_manual(cobranca, self.dono, f"c:{uuid.uuid4().hex}", VALOR)
        return self.ultima(cobranca)

    def test_a_mesma_pessoa_nunca_conta_por_duas(self) -> None:
        self.cada_combinacao("retidos", self.outra, self.aprovar, "pago", "libertado")

    def test_um_valor_diferente_nao_aprova_nem_fecha(self) -> None:
        for quem in ("ana", "rui"):
            for valor in (VALOR - 1, VALOR * 100, None, str(VALOR) + "0"):
                with self.subTest(quem=quem, valor=valor):
                    self.assertEqual(self.na_pagina("retidos", self.retida, "libertar", pessoa=quem, valor_visto_minor=valor), "valor_diferente")
            if quem == "ana":
                self.assertIsNone(self.linha("retidos", self.retida)["aprovou"])
                self.assertEqual(self.aprovar("pagina", "ana", self.retida), "falta_outra_pessoa")
        self.assertEqual(self.linha("retidos", self.retida)["aprovou"], "ana")
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_duas_que_leram_antes_da_primeira_nao_fecham_sem_saber(self) -> None:
        """A segunda assinou a pensar que era a primeira: recusa-se, e le outra vez."""
        dela = self.pedido("retidos", self.retida, "libertar", pessoa="rui", valor_visto_minor=VALOR)
        self.assertEqual(self.aprovar("pagina", "ana", self.retida), "falta_outra_pessoa")
        self.assertEqual(self.decide(*self.chave.assinar(dela)), "caso_mudou")
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.aprovar("pagina", "rui", self.retida), "pago")
        self.assertEqual(self.aprovar("pagina", "rui", self.retida), "caso_fora_da_lista")

    def test_duas_que_assinam_ao_mesmo_tempo_nao_fecham(self) -> None:
        self.assertEqual(self.ao_mesmo_tempo("retidos", self.retida, "libertar", valor_visto_minor=VALOR), ["falta_outra_pessoa", "caso_mudou"])
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_a_leitura_deixa_a_sessao_como_estava_e_nao_repete_linhas(self) -> None:
        self.assertEqual(self.na_pagina("retidos", self.retida, "recusar"), "recusado")
        outra_loja = self.criar_tenant()
        # O superutilizador salta a RLS: so o filtro por loja impede que cada linha venha uma vez por loja.
        self.semente.execute("SELECT platform.gestao_decididos('retidos'), current_setting('app.tenant_id', true), current_setting('app.leitura_breakglass', true)")
        linhas, loja, aberta = self.semente.fetchone()
        self.assertTrue(outra_loja)
        self.assertEqual(([l["loja"] for l in linhas if l["id"] == self.retida], loja, aberta), ([self.tenant], "", "off"))

    def test_uma_pessoa_recusa_sozinha_depois_de_outra_aprovar(self) -> None:
        self.assertEqual(self.aprovar("pagina", "ana", self.retida), "falta_outra_pessoa")
        self.assertEqual(self.na_pagina("retidos", self.retida, "recusar", pessoa="rui"), "recusado")
        linha = self.linha("retidos", self.retida)
        self.assertEqual((linha["como"], linha["quem"]), ("recusado", ["rui"]))

    def test_o_decidido_sai_ao_fim_de_sete_dias(self) -> None:
        self.assertEqual(self.na_pagina("retidos", self.retida, "recusar"), "recusado")
        self.linha("retidos", self.retida)
        self.semente.execute("ALTER TABLE platform.retained_payment_reviews DISABLE TRIGGER USER")
        self.semente.execute("UPDATE platform.retained_payment_reviews SET criado_at = criado_at - interval '7 days 1 minute' WHERE confirmacao_id = %s", (self.retida,))
        self.semente.execute("ALTER TABLE platform.retained_payment_reviews ENABLE TRIGGER USER")
        self.assertNotIn(self.retida, [l["id"] for l in self.linhas("retidos")])


class TestUmaParteJaPaga(_NaLista, so_as_sementes(retidos.TestOPagamentoPorConcluir)):
    def test_conta_o_que_a_loja_disse_ter_recebido_e_nao_o_valor_do_pedido(self) -> None:
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, VALOR // 4)[1], "parcial")
        resto = VALOR - VALOR // 4
        self.assertIs(self.linha("retidos", self.retem(resto))["parte_paga"], True)
        retida = self.ultima(self.cobranca)
        self.assertEqual(self.na_pagina("retidos", retida, "libertar", valor_visto_minor=VALOR), "valor_diferente")
        self.assertEqual([self.na_pagina("retidos", retida, "libertar", pessoa=p, valor_visto_minor=resto) for p in ("ana", "rui")],
                         ["falta_outra_pessoa", "pago"])


class TestRetomar(_NaLista, so_as_sementes(paradas.TestNinguemConfirma)):
    def aprovar(self, lado: str, quem: str, caso: str) -> str | int:
        if lado == "consola":
            return self.levantar(quem, caso, SEGREDO)
        self.confirmar(self.cursor, self.tenant)
        return self.na_pagina("paradas", caso, "retomar", pessoa=quem, prova="chamada", motivo=SEGREDO)

    def parada(self) -> str:
        self.assertEqual(self.parar()[0], 0)
        return self.viva()

    def test_a_mesma_pessoa_nunca_conta_por_duas(self) -> None:
        self.cada_combinacao("paradas", self.parada, self.aprovar, "levantada", "retomada")
        self.assertFalse(self.suspensas())

    def test_duas_que_assinam_ao_mesmo_tempo_nao_retomam(self) -> None:
        caso = self.parada()
        self.assertEqual(self.ao_mesmo_tempo("paradas", caso, "retomar", prova="chamada"), ["falta_outra_pessoa", "caso_mudou"])
        self.assertTrue(self.suspensas())

    def test_a_retomada_sai_ao_fim_de_sete_dias(self) -> None:
        caso = self.parada()
        for quem in ("ana", "rui"):
            self.aprovar("pagina", quem, caso)
        self.assertEqual(self.linha("paradas", caso)["como"], "retomada")
        self.semente.execute("ALTER TABLE platform.payment_confirmation_suspensions DISABLE TRIGGER USER")
        self.semente.execute("UPDATE platform.payment_confirmation_suspensions SET criado_at = criado_at - interval '8 days', "
                             "aprovado_at = aprovado_at - interval '8 days', levantado_at = levantado_at - interval '8 days' WHERE id = %s", (caso,))
        self.semente.execute("ALTER TABLE platform.payment_confirmation_suspensions ENABLE TRIGGER USER")
        self.assertNotIn(caso, [l["id"] for l in self.linhas("paradas")])

    def test_fica_a_prova_que_se_assinou_e_sem_uma_das_tres_nao_se_retoma(self) -> None:
        caso = self.parada()
        for prova in (None, "", "whatsapp"):
            with self.subTest(prova=prova), self.assertRaises(pg8000.dbapi.Error) as erro:
                self.na_pagina("paradas", caso, "retomar", prova=prova)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
        self.assertEqual([self.na_pagina("paradas", caso, "retomar", pessoa=p, prova=v) for p, v in (("ana", "documento"), ("rui", "presencial"))],
                         ["falta_outra_pessoa", "levantada"])
        self.semente.execute("SELECT aprovado_por, aprovado_prova, levantado_por, levantado_prova FROM platform.payment_confirmation_suspensions WHERE id = %s", (caso,))
        self.assertEqual(tuple(self.semente.fetchone()), ("ana", "documento", "rui", "presencial"))


class TestLevantarASuspensao(_NaLista, so_as_sementes(casos.TestResponderAosCasos)):
    def test_quem_suspendeu_de_um_lado_nao_levanta_do_outro(self) -> None:
        for primeiro, segundo in product(LADOS, LADOS):
            with self.subTest(primeiro=primeiro, segundo=segundo):
                loja = self.loja()
                caso = self.caso(loja, "trust", casos.CONTA)
                self.assertIn(self.responder(primeiro, "ana", "suspender-loja", caso), ("loja_a_suspender", 0))
                self.semente.execute(
                    "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, case_id, justificacao_salto) "
                    "VALUES (%s, %s, 'suspensao', 'humana', 'x', 'loja_suspensa', md5('pessoa:ana')::uuid::text, %s, 'x')", (loja, f"caso:{caso}", caso))
                self.semente.execute("UPDATE platform.review_case SET efeito_pendente_at = NULL WHERE id = %s", (caso,))
                self.assertIn(self.responder(segundo, "ana", "levantar-suspensao", caso), ("caso_da_mesma_pessoa", 1))
                self.assertIn(self.responder(segundo, "rui", "levantar-suspensao", caso), ("suspensao_a_levantar", 0))

    def responder(self, lado: str, quem: str, resposta: str, caso: str) -> str | int:
        return self.na_pagina("casos", caso, resposta, pessoa=quem) if lado == "pagina" else na_consola(quem, "casos", f"{resposta} {caso}", MOTIVO)[0]


class TestADescida(NaPagina, so_as_sementes(casos.TestResponderAosCasos)):
    def test_desce_e_volta_a_subir_com_as_funcoes_de_antes(self) -> None:
        def corpos() -> list[str]:
            self.semente.execute(
                "SELECT pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.pronamespace = 'platform'::regnamespace "
                "AND p.proname IN ('gestao_decidir', 'gestao_com_vista', 'gestao_leitura_linhas', 'breakglass_ler', 'gestao_decididos') ORDER BY p.proname")
            return [c for (c,) in self.semente.fetchall()]
        depois = corpos()
        self.addCleanup(alembic, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        antes = corpos()
        self.assertEqual((len(antes), any("valor_visto_minor" in c or "aprovou_em" in c for c in antes)), (4, False))
        alembic_ok("upgrade", "head")
        self.assertEqual(corpos(), depois)


del _NaLista
