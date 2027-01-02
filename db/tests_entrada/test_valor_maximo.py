"""Ate quanto pode ir um pedido, dito com o carrinho e nao so ao criar (KAM-682), pelo COM contra a base real."""

from __future__ import annotations

import unittest

from tests_entrada.encomendas import SKU, EncomendasDoCom

PRECO = 1_000
MEIOS = "transferencia,numerario_loja"


class TestValorMaximo(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_DEFINICOES_DA_LOJA": "ligada", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.oferta(preco_minor=PRECO)
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo', 'Transfira para a conta 999 000 400.')", (self.tenant,))

    def limites(self, plano: int, confianca: int, por_entregar: int | None = None) -> None:
        self.tecto(plano)
        self.cursor.execute(
            "UPDATE platform.trust_level SET tecto_pedido_minor = %s, por_entregar_max_minor = %s WHERE tenant_id = %s",
            (confianca, por_entregar, self.tenant))

    def numerario(self, ligado: bool, versao: int = 0) -> None:
        codigo, lida = self.chamar(
            "update-store-setting", {"chave": "pagamento.numerario_loja", "valor": ligado, "versao": versao}, actor="dono")
        self.assertEqual(codigo, 200, lida)

    def propor(self, qty: int, **mais) -> tuple[int, str | None]:
        """`(estado, maximo ou erro)`."""
        corpo = {"contact_id": self.contacto, "draft_id": "d-1", "draft_version": 1, "entrega_modo": "levantamento",
                 "linhas": [{"sku": SKU, "qty": qty}], "com_meios": True, "com_maximo": True, **mais}
        codigo, lida = self.chamar("propose-cart", corpo)
        return codigo, lida["valor"].get("maximo_minor") if codigo == 200 else lida["erro"]

    def test_diz_o_menor_dos_dois_limites_so_a_quem_o_passa_e_o_pediu(self) -> None:
        for plano, confianca in ((2_000, 3_000), (3_000, 2_000)):
            with self.subTest(plano=plano, confianca=confianca):
                self.limites(plano, confianca)
                self.assertEqual(self.propor(2), (200, None))
                self.assertEqual(self.propor(3), (200, "2000"))
                self.assertEqual(self.propor(3, com_maximo=False), (200, None))

    def test_a_criacao_continua_a_recusar(self) -> None:
        """O limite pode descer entre o carrinho e o toque."""
        corpo = self.confirmacao()
        self.limites(PRECO - 1, PRECO - 1)
        self.assertEqual(self.recusa(corpo), "LIMIT_EXCEEDED")
        self.assertEqual(self.contar("orders_mirror"), 0)

    def test_com_o_limite_do_por_entregar_ligado(self) -> None:
        """KAM-676: quem paga ao receber so leva o limite do plano, e o por entregar nao se diz em numeros."""
        self.limites(5_000, 2_000, 2_000)
        self.assertEqual(self.propor(3), (200, "2000"))
        # Cabe num pedido, e nao no que a loja pode ter por entregar: continua recusado, sem numero.
        self.criar(self.confirmacao())
        self.assertEqual(self.propor(2), (429, "LIMIT_EXCEEDED"))
        self.numerario(True)
        self.assertEqual(self.propor(3), (200, None))
        self.assertEqual(self.propor(6), (200, "5000"))


if __name__ == "__main__":
    unittest.main()
