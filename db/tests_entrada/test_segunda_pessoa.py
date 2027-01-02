"""Acima do limiar das duas pessoas, o COM so vende pelo que a loja sabe confirmar (KAM-433).

Contra a base real, porque o que decide sao as tabelas: o limiar do `entitlements`, a
`payment_confirmers` e o `contacts.papel`. A confirmacao em si mede-se em
`tests_agr/test_segunda_pessoa.py`.
"""

from __future__ import annotations

import unittest

from tests import factories
from tests_entrada.encomendas import SKU, TECTO, EncomendasDoCom

LIMIAR = 2_000_000
MEIOS = "transferencia,multicaixa_express,numerario_loja"


class TestSegundaPessoa(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_MEIOS_DE_PAGAMENTO": MEIOS, "COM_SEGUNDA_PESSOA": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.limites(manual_dupla_acima_minor=LIMIAR)
        self.conta("manual", "ativo")
        self.precos(LIMIAR + 1)
        self.dono = self.pessoa("dono")

    def limites(self, **mais: int) -> None:
        self.cursor.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        factories.entitlement(self.cursor, self.tenant, modulo="pagamentos", limites={"manual_max_minor": TECTO, **mais})

    def conta(self, provider: str, estado: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES "
            "('pme', %s, %s, gen_random_uuid()::text, 'conta_pme_fora_plataforma', %s, 'Transfira para a conta 999.')",
            (self.tenant, provider, estado))

    def precos(self, preco: int) -> None:
        self.cursor.execute("UPDATE platform.offer_terms SET preco_minor = %s WHERE tenant_id = %s AND sku = %s",
                            (preco, self.tenant, SKU))

    def pessoa(self, papel: str, *, segunda: bool = False, ativo: bool = True, contacto: str | None = None) -> str:
        contacto = contacto or factories.contacto(self.cursor, self.tenant)
        if papel == "dono":
            self.cursor.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (contacto,))
        self.cursor.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo) "
            "VALUES (%s, %s, %s, %s, %s)", (self.tenant, contacto, papel, segunda, ativo))
        return contacto

    def propor(self) -> tuple[int, list | str]:
        rascunho = {"contact_id": self.contacto, "draft_id": "d-1", "draft_version": 1,
                    "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": 1}]}
        codigo, corpo = self.chamar("propose-cart", {**rascunho, "com_meios": True})
        return codigo, corpo["valor"]["meios"] if codigo == 200 else corpo["erro"]

    def test_ate_ao_limiar_passa_e_um_centimo_acima_recusa_se_antes_de_haver_encomenda(self) -> None:
        self.precos(LIMIAR)
        self.assertEqual(self.propor(), (200, ["transferencia"]))
        corpo = {**self.confirmacao(), "meio_pagamento": "transferencia"}
        # O dono sobe o preco um centimo entre o resumo e o toque.
        self.precos(LIMIAR + 1)
        self.assertEqual(self.propor(), (429, "LIMIT_EXCEEDED"))
        self.assertEqual(self.recusa({**corpo, "total_esperado_minor": LIMIAR + 1}), "LIMIT_EXCEEDED")
        sem_meio = {k: v for k, v in corpo.items() if k != "meio_pagamento"}
        self.assertEqual(self.recusa({**sem_meio, "total_esperado_minor": LIMIAR + 1}), "LIMIT_EXCEEDED")
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (0, 0))

    def test_acima_do_limiar_a_proposta_diz_ate_quanto_vai_um_pedido(self) -> None:
        """KAM-682: a uma loja com uma pessoa so, o maximo e o que ela confirma sozinha."""
        corpo = {"contact_id": self.contacto, "draft_id": "d-1", "draft_version": 1, "entrega_modo": "levantamento",
                 "linhas": [{"sku": SKU, "qty": 1}], "com_meios": True, "com_maximo": True}
        propor = lambda: self.chamar("propose-cart", corpo)  # noqa: E731
        self.assertEqual(propor()[1]["valor"]["maximo_minor"], str(LIMIAR))
        self.precos(LIMIAR)
        self.assertNotIn("maximo_minor", propor()[1]["valor"])
        # Com o nivel da loja mais abaixo, e esse.
        self.precos(LIMIAR + 1)
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = %s WHERE tenant_id = %s", (LIMIAR - 1, self.tenant))
        self.assertEqual(propor()[1]["valor"]["maximo_minor"], str(LIMIAR - 1))
        # Sem limiar nenhum total serve, e nao ha valor que dizer.
        self.limites()
        self.assertEqual(propor()[0], 429)

    def test_sem_limiar_declarado_nega_como_a_base(self) -> None:
        self.limites()
        self.precos(100)
        self.assertEqual(self.propor(), (429, "LIMIT_EXCEEDED"))

    def test_com_a_segunda_pessoa_vende_se_como_sempre(self) -> None:
        self.pessoa("funcionario", segunda=True)
        self.assertEqual(self.propor(), (200, ["transferencia"]))
        criada = self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})
        self.assertEqual(criada["meioPagamento"], "transferencia")

    def test_quem_nao_conta_como_segunda_pessoa(self) -> None:
        casos = {
            "sem poder dar a segunda": lambda: self.pessoa("funcionario"),
            "desactivada": lambda: self.pessoa("funcionario", segunda=True, ativo=False),
            "o proprio cliente": lambda: self.pessoa("funcionario", segunda=True, contacto=self.contacto),
            "apagada": lambda: self.cursor.execute(
                "UPDATE platform.contacts SET erased_at = now() WHERE contact_id = %s",
                (self.pessoa("funcionario", segunda=True),)),
        }
        for nome, semear in casos.items():
            with self.subTest(nome):
                self.nova_loja()
                semear()
                self.assertEqual(self.propor(), (429, "LIMIT_EXCEEDED"))

    def test_a_segunda_pessoa_de_outra_loja_nao_serve(self) -> None:
        daqui = self.tenant
        self.nova_loja()
        self.pessoa("funcionario", segunda=True)
        self.assertEqual(self.propor(), (200, ["transferencia"]))
        self.tenant, dali = daqui, self.tenant
        self.contacto = factories.contacto(self.cursor, self.tenant)
        self.assertNotEqual(daqui, dali)
        self.assertEqual(self.propor(), (429, "LIMIT_EXCEEDED"))

    def test_o_dono_que_nao_confirma_nao_da_a_primeira(self) -> None:
        self.pessoa("funcionario", segunda=True)
        self.cursor.execute("UPDATE platform.payment_confirmers SET ativo = false WHERE contact_id = %s", (self.dono,))
        self.assertEqual(self.propor(), (429, "LIMIT_EXCEEDED"))

    def test_com_o_multicaixa_express_so_se_oferece_esse_e_nao_se_muda_para_outro(self) -> None:
        self.conta("proxypay_rps", "teste_sandbox_ok")
        self.assertEqual(self.propor(), (200, ["multicaixa_express"]))
        corpo = self.confirmacao()
        codigo, resposta = self.chamar("create-order", {**corpo, "meio_pagamento": "transferencia"})
        self.assertEqual((codigo, resposta["motivo"], resposta["meios"]), (400, "meio_inactivo", ["multicaixa_express"]))
        encomenda = self.criar({**corpo, "meio_pagamento": "multicaixa_express"})["orderId"]
        pedido = {"order_id": encomenda, "contact_id": self.contacto}
        self.assertEqual(self.chamar("change-payment-method", pedido)[1]["valor"]["meios"], ["multicaixa_express"])
        self.assertEqual(self.chamar("change-payment-method", {**pedido, "meio": "transferencia"})[1]["motivo"], "meio_inactivo")


if __name__ == "__main__":
    unittest.main()
