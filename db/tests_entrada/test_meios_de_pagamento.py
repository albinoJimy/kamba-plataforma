"""O meio de pagamento na encomenda, pelo COM contra a base real (KAM-400).

Das linhas da «Ramificacao do fluxo» do ticket, ficam aqui as que a base decide: o meio
desligado, a loja sem nenhum, o que muda entre as duas transaccoes da criacao, e a mudanca
depois da encomenda. A cobranca mede-se em `tests_pagamentos` e na suite do PAY; a pergunta,
na do AGR.
"""

from __future__ import annotations

import concurrent.futures
import unittest

from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import EncomendasDoCom
from tests_entrada.test_zonas_de_entrega import TestZonasDeEntrega

MEIOS = "transferencia,multicaixa_express,numerario_loja,numerario_entrega"
TROCAS = 6


class TestMeiosDePagamento(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_DEFINICOES_DA_LOJA": "ligada", "COM_ZONAS_DE_ENTREGA": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.conta("proxypay_rps", "teste_sandbox_ok", None)
        self.conta("manual", "ativo", "Transfira para a conta 999 000 400.")

    def conta(self, provider: str, estado: str, instrucoes: str | None) -> None:
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES "
            "('pme', %s, %s, gen_random_uuid()::text, 'conta_pme_fora_plataforma', %s, %s)",
            (self.tenant, provider, estado, instrucoes))

    def definir(self, chave: str, valor: bool, versao: int = 0) -> tuple[int, dict]:
        return self.chamar("update-store-setting", {"chave": f"pagamento.{chave}", "valor": valor, "versao": versao}, actor="dono")

    def mudar(self, encomenda: str, meio: str | None = None, contacto: str | None = None) -> tuple[int, dict]:
        corpo = {"order_id": encomenda, "contact_id": contacto or self.contacto}
        return self.chamar("change-payment-method", corpo if meio is None else {**corpo, "meio": meio})

    def eventos(self) -> list[str]:
        self.cursor.execute(
            "SELECT envelope->'payload'->>'meio' FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'order.payment_method_changed' ORDER BY id", (self.tenant,))
        return [x[0] for x in self.cursor.fetchall()]

    def na_base(self) -> list[str | None]:
        self.cursor.execute("SELECT meio_pagamento FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        return [x[0] for x in self.cursor.fetchall()]

    def test_a_loja_declara_e_a_encomenda_guarda_o_escolhido(self) -> None:
        corpo = self.confirmacao()
        rascunho = {k: corpo[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
        propor = lambda: self.chamar("propose-cart", {**rascunho, "com_meios": True})[1]["valor"]["meios"]  # noqa: E731
        self.assertEqual(propor(), ["transferencia", "multicaixa_express"])
        self.assertEqual(self.definir("numerario_loja", True)[0], 200)
        self.assertEqual(self.definir("numerario_entrega", True)[0], 200)
        # Para levantar, o dinheiro na entrega nao aparece.
        self.assertEqual(propor(), ["transferencia", "multicaixa_express", "numerario_loja"])
        criada = self.criar({**corpo, "meio_pagamento": "numerario_loja"})
        repetida = self.criar({**corpo, "meio_pagamento": "transferencia"})
        self.assertEqual((criada["meioPagamento"], repetida["meioPagamento"], repetida["orderId"]),
                         ("numerario_loja", "numerario_loja", criada["orderId"]))
        self.assertEqual(self.na_base(), ["numerario_loja"])

    def test_sem_encomenda_a_loja_diz_por_onde_se_paga(self) -> None:
        """KAM-681. Os mesmos do carrinho; o dinheiro na entrega so com uma zona, e nenhum sem conta."""
        ler = lambda: self.chamar("payment-methods", {"contact_id": self.contacto})  # noqa: E731
        self.assertEqual(ler(), (200, {"tipo": "ok", "valor": {"meios": ["transferencia", "multicaixa_express"]}}))
        self.definir("numerario_loja", True)
        self.definir("numerario_entrega", True)
        self.definir("transferencia", False)
        self.assertEqual(ler()[1]["valor"]["meios"], ["multicaixa_express", "numerario_loja"])
        codigo, resposta = self.chamar("save-delivery-zone", {
            "id": None, "versao": 0, "nome": "Kilamba", "provincia": "Luanda", "municipio": "Belas", "bairros": [],
            "preco_minor": "100000", "currency": "AOA", "activa": True}, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        self.assertEqual(ler()[1]["valor"]["meios"], ["multicaixa_express", "numerario_loja", "numerario_entrega"])
        # KAM-676. No limite do que tem por entregar, a loja so aceita quem paga ao receber.
        self.criar({**self.confirmacao(), "meio_pagamento": "multicaixa_express"})
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = 1, por_entregar_max_minor = 1 WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(ler()[1]["valor"]["meios"], ["numerario_loja", "numerario_entrega"])
        self.assertEqual(self.chamar("payment-methods", {"contact_id": self.contacto}, actor="dono")[0], 404)
        self.cursor.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(ler()[1]["valor"]["meios"], [])

    def test_um_meio_sem_conta_nao_se_liga_e_um_desligado_nao_regista(self) -> None:
        corpo = self.confirmacao()
        self.cursor.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE tenant_id = %s AND provider = 'manual'",
                            (self.tenant,))
        self.assertEqual(self.definir("numerario_loja", True)[0], 404)
        for meio in ("transferencia", "numerario_loja"):
            codigo, resposta = self.chamar("create-order", {**corpo, "meio_pagamento": meio})
            self.assertEqual((codigo, resposta["motivo"], resposta["meios"]), (400, "meio_inactivo", ["multicaixa_express"]))
        self.assertEqual(self.definir("multicaixa_express", False)[0], 200)
        codigo, resposta = self.chamar("create-order", {**corpo, "meio_pagamento": "multicaixa_express"})
        self.assertEqual((codigo, resposta["motivo"], resposta["meios"]), (400, "loja_sem_meios", []))
        self.assertEqual((self.na_base(), self.contar("stock_reservations")), ([], 0))

    def test_mudar_depois_de_criada_emite_um_evento_por_mudanca(self) -> None:
        encomenda = self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})["orderId"]
        codigo, lida = self.mudar(encomenda)
        self.assertEqual((codigo, lida["valor"]["meio"], lida["valor"]["mudou"]), (200, "transferencia", False))
        self.assertTrue(self.mudar(encomenda, "multicaixa_express")[1]["valor"]["mudou"])
        self.assertFalse(self.mudar(encomenda, "multicaixa_express")[1]["valor"]["mudou"])
        self.assertEqual((self.na_base(), self.eventos()), (["multicaixa_express"], ["multicaixa_express"]))
        outro = factories.contacto(self.cursor, self.tenant)
        self.assertEqual(self.mudar(encomenda, "transferencia", outro)[0], 404)
        self.assertEqual(self.mudar(encomenda, "numerario_loja")[1]["motivo"], "meio_inactivo")
        self.assertEqual(self.eventos(), ["multicaixa_express"])

    def test_toques_ao_mesmo_tempo_deixam_o_ultimo_evento_igual_a_encomenda(self) -> None:
        encomenda = self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})["orderId"]
        meios = ["multicaixa_express", "transferencia"] * (TROCAS // 2)
        with concurrent.futures.ThreadPoolExecutor(TROCAS) as fios:
            respostas = list(fios.map(lambda m: self.mudar(encomenda, m), meios))
        self.assertEqual({codigo for codigo, _ in respostas}, {200})
        eventos = self.eventos()
        self.assertEqual(len(eventos), sum(r["valor"]["mudou"] for _, r in respostas))
        self.assertEqual(self.na_base(), eventos[-1:])


class TestNoLimiteComNumerarioNaEntrega(EncomendasDoCom):
    """KAM-676: uma loja que ja nao pode receber antes de entregar."""

    gravar = TestZonasDeEntrega.gravar
    conta = TestMeiosDePagamento.conta
    definir = TestMeiosDePagamento.definir

    def nova_loja(self) -> None:
        super().nova_loja()
        self.conta("manual", "ativo", "Transfira para a conta 999 000 400.")

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "COM_MORADA_DE_ENTREGA": "1", "COM_ZONAS_DE_ENTREGA": "1", "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"),
            **node.chaves_de_identidade(), **segredos})

    def test_por_escolher_oferece_a_modalidade_em_que_se_paga_ao_receber(self) -> None:
        """Por escolher, o rascunho vem como levantamento, e a loja recusava o carrinho sem perguntar como o queriam receber."""
        self.gravar("Kilamba")
        base = self.confirmacao()
        rascunho = {c: base[c] for c in ("contact_id", "draft_id", "draft_version", "entrega_modo", "linhas")}

        def propor(**mais) -> tuple[int, dict]:
            codigo, lida = self.chamar("propose-cart", {**rascunho, "com_meios": True, "com_opcoes_de_entrega": True, **mais})
            return codigo, lida.get("valor", lida)

        self.assertEqual(self.definir("numerario_entrega", True)[0], 200)
        self.assertEqual(propor()[1]["opcoes_de_entrega"]["modalidades"], ["levantamento", "entrega"])
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = 1, por_entregar_max_minor = 1 WHERE tenant_id = %s",
                            (self.tenant,))
        codigo, lida = propor()
        self.assertEqual((codigo, lida["meios"], lida["opcoes_de_entrega"]["modalidades"]), (200, [], ["entrega"]), lida)
        codigo, lida = propor(entrega_modo="entrega")
        self.assertEqual((codigo, lida["meios"], lida["opcoes_de_entrega"]["modalidades"]),
                         (200, ["numerario_entrega"], ["levantamento", "entrega"]), lida)
        # Quem nao sabe ler as modalidades, e a loja sem pagamento ao receber, continuam recusados.
        self.assertEqual(propor(com_opcoes_de_entrega=False)[0], 429)
        self.assertEqual(self.definir("numerario_entrega", False, 1)[0], 200)
        self.assertEqual(propor()[0], 429)


if __name__ == "__main__":
    unittest.main()
