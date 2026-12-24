"""O ponto de levantamento na encomenda, pelo COM contra a base real (KAM-397).

As linhas da «Ramificacao do fluxo» do ticket que passam pela base tem aqui um caso. A
transitoria e a parcial decidem-se no AGR, e medem-se la. O que so aqui se mede e o prazo de
uma leitura presa numa tranca, e o ponto que muda entre as duas transaccoes da criacao.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import time
import unittest

import ligacao
from tests import factories
from tests_entrada.encomendas import PRECO, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

SEMPRE = ["00:00-24:00"] * 7


class TestPontosDeLevantamento(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_PONTOS_DE_LEVANTAMENTO": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.ponto = self.gravar("Maianga")["id"]

    def gravar(self, nome: str, *, ident: str | None = None, versao: int = 0, activo: bool = True,
               horario: list[str] = SEMPRE) -> dict:
        codigo, resposta = self.chamar("save-pickup-point", {
            "id": ident, "versao": versao, "nome": nome, "endereco": "Rua da Samba, 12, Maianga",
            "contacto_publico": "999 000 397", "horario": horario, "preparacao_min": 30, "activo": activo,
        }, actor="dono")
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]

    def marcar(self, *pontos: str, horas: str | None = "", dias: int = 1, daqui_a: int = 0) -> tuple[int, dict]:
        """Hoje e os dias seguintes, na data de Luanda. Sem horas, fechado; a `None`, desmarcados."""
        # A data le-se uma vez por ensaio: a meia-noite podia cair entre marcar e desmarcar.
        self.hoje = getattr(self, "hoje", None) or (
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).date()
        hoje = self.hoje + datetime.timedelta(days=daqui_a)
        ate = hoje + datetime.timedelta(days=dias - 1)
        return self.chamar(
            "mark-pickup-days", {"pontos": list(pontos), "de": str(hoje), "ate": str(ate), "horas": horas}, actor="dono")

    @staticmethod
    def dia_de(pronto_desde: str) -> datetime.date:
        instante = datetime.datetime.fromisoformat(pronto_desde.replace("Z", "+00:00"))
        return (instante + datetime.timedelta(hours=1)).date()

    def propor(self, **campos) -> dict:
        """O que o AGR pede com a flag dele ligada: o carrinho, e onde se levanta."""
        base = self.confirmacao()
        self.rascunho = {k: base[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
        codigo, proposta = self.chamar("propose-cart", {**self.rascunho, "com_ponto": True, **campos})
        self.assertEqual(codigo, 200, proposta)
        return proposta["valor"]

    def para_levantar(self) -> dict:
        valor = self.propor()
        return {**self.rascunho, "cart_id": valor["cart_id"], "total_esperado_minor": valor["total_minor"],
                "levantamento_ponto_id": valor["levantamento"]["id"]}

    def assert_nada_criado(self) -> None:
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (0, 0))

    def _prender_o_commit_do_recibo(self) -> None:
        """A primeira transaccao para no `COMMIT`, com o ponto ja lido, ate a tranca 397 se soltar."""
        def soltar() -> None:
            self.cursor.execute("DROP TRIGGER IF EXISTS ensaio_kam397 ON platform.order_intents")
            self.cursor.execute("DROP FUNCTION IF EXISTS platform.ensaio_kam397()")

        self.addCleanup(soltar)
        self.cursor.execute(
            "CREATE FUNCTION platform.ensaio_kam397() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN PERFORM pg_advisory_xact_lock(397); RETURN NULL; END $$")
        self.cursor.execute(
            "CREATE CONSTRAINT TRIGGER ensaio_kam397 AFTER INSERT ON platform.order_intents "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION platform.ensaio_kam397()")

    def _criar_com_o_dono_a_meio(self, corpo: dict, muda) -> tuple[int, dict]:
        """Cria, com `muda` a correr depois da primeira transaccao ler o ponto e antes da segunda."""
        self._prender_o_commit_do_recibo()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("SELECT pg_advisory_xact_lock(397)")
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            try:
                criacao = fios.submit(self.chamar, "create-order", corpo)

                def presa() -> bool:
                    self.cursor.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' AND wait_event = 'advisory'")
                    return self.cursor.fetchone()[0] == 1

                self.assertTrue(esperar_por(presa, 20, 0.02))
                muda()
            finally:
                tranca.rollback()
            return criacao.result(timeout=30)

    # --------------------------------------------------------------- ensaios

    def test_caminho_feliz_um_so_ponto_vem_escolhido_e_fica_na_encomenda(self) -> None:
        corpo = self.para_levantar()
        self.assertEqual(corpo["levantamento_ponto_id"], self.ponto)
        criada = self.criar(corpo)
        onde = criada["levantamento"]
        self.assertEqual(
            (onde["id"], onde["nome"], onde["endereco"], onde["contactoPublico"], onde["horario"]),
            (self.ponto, "Maianga", "Rua da Samba, 12, Maianga", "+244999000397", SEMPRE))
        self.assertIsNotNone(onde["prontoDesde"])
        self.cursor.execute(
            "SELECT levantamento_ponto_id::text, levantamento_ponto_nome, total_minor "
            "  FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.cursor.fetchone()), (self.ponto, "Maianga", PRECO))
        repetida = self.criar(corpo)
        self.assertEqual((repetida["orderId"], repetida["levantamento"]["id"]), (criada["orderId"], self.ponto))
        self.assertIn('"outcome":"levantamento_com_ponto"', self.com.diagnostico().replace(" ", ""))
        codigo, lida = self.chamar("get-order", {"order_id": criada["orderId"]})
        self.assertEqual((codigo, lida["valor"]["levantamentoPonto"]), (200, "Maianga"))

    def test_com_dois_pontos_o_cliente_escolhe(self) -> None:
        outro = self.gravar("Talatona")["id"]
        falta = self.propor()["levantamento"]
        self.assertEqual((falta["motivo"], [p["nome"] for p in falta["pontos"]]), ("ponto_em_falta", ["Maianga", "Talatona"]))
        self.assertEqual(self.propor(levantamento_ponto_id=outro)["levantamento"]["nome"], "Talatona")

    def test_validacao_ponto_desligado_ou_de_outra_loja(self) -> None:
        corpo = self.para_levantar()
        outra_loja = factories.tenant(self.cursor)
        self.cursor.execute(
            "INSERT INTO platform.pickup_points (tenant_id, nome, endereco, horario, preparacao_min, actor_type, actor_id) "
            "VALUES (%s, 'Viana', 'Estrada de Viana', %s, 1, 'owner', 'd') RETURNING id::text", (outra_loja, SEMPRE))
        alheio = self.cursor.fetchone()[0]
        self.gravar("Maianga", ident=self.ponto, versao=1, activo=False)
        self.gravar("Talatona")
        for ponto in (self.ponto, alheio):
            with self.subTest(ponto=ponto):
                proposta = self.propor(levantamento_ponto_id=ponto)["levantamento"]
                codigo, resposta = self.chamar("create-order", {**corpo, "levantamento_ponto_id": ponto})
                self.assertEqual((codigo, resposta["erro"], resposta["motivo"], proposta["motivo"]),
                                 (400, "VALIDATION_ERROR", "ponto_indisponivel", "ponto_indisponivel"))
                self.assertEqual([p["nome"] for p in resposta["pontos"]], ["Talatona"])
        self.assertEqual(self.recibos(), [])
        self.assert_nada_criado()

    def test_permanente_uma_loja_sem_pontos(self) -> None:
        self.gravar("Maianga", ident=self.ponto, versao=1, activo=False)
        self.assertEqual(self.propor()["levantamento"], {"motivo": "loja_sem_pontos", "pontos": []})

    def test_timeout_a_leitura_dos_pontos_presa_nao_confirma(self) -> None:
        corpo = self.para_levantar()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("LOCK TABLE platform.pickup_points IN ACCESS EXCLUSIVE MODE")
        try:
            antes = time.monotonic()
            codigo, resposta = self.chamar("create-order", corpo)
            demorou = time.monotonic() - antes
            proposta = self.propor()["levantamento"]
        finally:
            tranca.rollback()
        self.assertEqual((codigo, resposta["erro"], resposta["motivo"]), (504, "UPSTREAM_TIMEOUT", "prazo"))
        self.assertEqual(proposta["motivo"], "prazo")
        self.assertTrue(0.9 < demorou < 3, f"o prazo e de um segundo, e demorou {demorou:.2f}")
        self.assertEqual(self.recibos(), [])
        self.assert_nada_criado()
        # Repetir o mesmo toque cria.
        self.criar(corpo)

    def test_concorrente_o_horario_muda_e_a_confirmacao_leva_o_novo(self) -> None:
        corpo = self.para_levantar()
        novo = ["09:00-17:00"] * 7
        codigo, resposta = self._criar_com_o_dono_a_meio(
            corpo, lambda: self.gravar("Maianga", ident=self.ponto, versao=1, horario=novo))
        self.assertEqual((codigo, resposta["valor"]["levantamento"]["horario"]), (200, novo))
        # Qual era o horario em cada instante fica no `audit_log`.
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity = 'pickup_points'", (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 2)

    def test_concorrente_o_ponto_desligado_a_meio_nao_cria(self) -> None:
        corpo = self.para_levantar()
        codigo, resposta = self._criar_com_o_dono_a_meio(
            corpo, lambda: self.gravar("Maianga", ident=self.ponto, versao=1, activo=False))
        self.assertEqual((codigo, resposta["motivo"]), (400, "loja_sem_pontos"))
        self.assertEqual(self.recibos(), ["falhada"])
        self.assert_nada_criado()

    # KAM-474: os dias marcados

    def test_um_dia_fechado_muda_a_previsao_e_desmarcado_volta(self) -> None:
        antes = self.propor()["levantamento"]["prontoDesde"]
        codigo, marcado = self.marcar(self.ponto, dias=3)
        self.assertEqual(codigo, 200, marcado)
        [periodo] = marcado["valor"]["pontos"][0]["diasMarcados"]
        self.assertEqual(self.marcar(self.ponto, dias=3)[1]["valor"]["pontos"][0]["versao"], 2, "repetir nao escreve")
        fechada = self.propor()["levantamento"]
        self.assertEqual(fechada["diasMarcados"], [periodo])
        ate = datetime.date.fromisoformat(periodo[11:21])
        self.assertEqual(self.dia_de(fechada["prontoDesde"]), ate + datetime.timedelta(days=1))
        self.assertEqual(self.marcar(self.ponto, dias=3, horas=None)[0], 200)
        self.assertLess(self.propor()["levantamento"]["prontoDesde"][:16], fechada["prontoDesde"][:16])
        self.assertGreaterEqual(self.propor()["levantamento"]["prontoDesde"][:16], antes[:16])

    def test_permanente_fechada_dois_meses_sai_sem_previsao(self) -> None:
        # Dois periodos: um so acabava no ultimo dia que a previsao procura, e perto da meia-noite falhava.
        self.assertEqual(self.marcar(self.ponto, dias=60)[0], 200)
        self.assertEqual(self.marcar(self.ponto, dias=60, daqui_a=60)[0], 200)
        onde = self.propor()["levantamento"]
        self.assertIsNone(onde["prontoDesde"])
        self.assertEqual(len(onde["diasMarcados"]), 2)

    def test_parcial_um_ponto_de_outra_loja_e_nenhum_se_marca(self) -> None:
        outra_loja = factories.tenant(self.cursor)
        self.cursor.execute(
            "INSERT INTO platform.pickup_points (tenant_id, nome, endereco, horario, preparacao_min, actor_type, actor_id) "
            "VALUES (%s, 'Viana', 'Estrada de Viana', %s, 1, 'owner', 'd') RETURNING id::text", (outra_loja, SEMPRE))
        alheio = self.cursor.fetchone()[0]
        self.assertEqual(self.marcar(self.ponto, alheio)[0], 404)
        self.cursor.execute(
            "SELECT count(*) FROM platform.pickup_points WHERE tenant_id = ANY(%s::uuid[]) AND dias_marcados <> '{}'",
            ([self.tenant, outra_loja],))
        self.assertEqual(self.cursor.fetchone()[0], 0)

    def test_concorrente_o_dono_fecha_o_dia_e_a_confirmacao_leva_a_data_nova(self) -> None:
        corpo = self.para_levantar()
        codigo, resposta = self._criar_com_o_dono_a_meio(
            corpo, lambda: self.assertEqual(self.marcar(self.ponto)[0], 200))
        self.assertEqual(codigo, 200, resposta)
        onde = resposta["valor"]["levantamento"]
        [periodo] = onde["diasMarcados"]
        self.assertGreater(str(self.dia_de(onde["prontoDesde"])), periodo[11:21])

    def test_a_pagina_do_dono_conta_as_encomendas_por_levantar(self) -> None:
        self.criar(self.para_levantar())
        codigo, lista = self.chamar("pickup-points", {"todos": True}, actor="dono")
        self.assertEqual((codigo, lista["valor"]["porLevantar"]), (200, {self.ponto: 1}))

    def test_quem_nao_pede_o_ponto_continua_a_vender(self) -> None:
        base = self.confirmacao()
        self.assertIsNone(self.criar(base)["levantamento"])
        self.assertNotIn("levantamento", self.propor(com_ponto=False))


if __name__ == "__main__":
    unittest.main()
