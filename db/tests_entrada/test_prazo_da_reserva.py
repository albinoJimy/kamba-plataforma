"""O prazo para pagar que a loja escolhe, pelo COM contra a base real (KAM-398).

Das linhas da «Ramificacao do fluxo» do ticket, ficam aqui as que a base decide: o caminho
feliz (a encomenda e a reserva com o prazo da loja), o timeout e os dois toques (uma so
encomenda), a permanente (o stock esgotou) e a parcial (sem reserva nao ha encomenda). A cobranca mede-se na suite do
PAY, e a conversa na do AGR.
"""

from __future__ import annotations

import concurrent.futures
import unittest

from tests_entrada.encomendas import SKU, EncomendasDoCom

MEIOS = "transferencia,multicaixa_express,numerario_loja"
FOLGA_MIN = 15


class TestPrazoDaReserva(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "KAMBA_REVISAO_DA_ENCOMENDA": "ligada", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        for provider, estado, instrucoes in (
            ("proxypay_rps", "teste_sandbox_ok", None), ("manual", "ativo", "Transfira para a conta 999 000 398.")):
            self.cursor.execute(
                "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
                " liquidacao_destino, estado, manual_instrucoes) VALUES "
                "('pme', %s, %s, gen_random_uuid()::text, 'conta_pme_fora_plataforma', %s, %s)",
                (self.tenant, provider, estado, instrucoes))

    def prazo(self, meio: str, minutos: int, versao: int = 0) -> int:
        return self.chamar("update-store-setting", {
            "chave": f"reserva.prazo_{meio}_min", "valor": minutos, "versao": versao}, actor="dono")[0]

    def na_base(self) -> list[tuple[str | None, int | None]]:
        self.cursor.execute(
            "SELECT meio_pagamento, prazo_reserva_min FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def reservas(self) -> list[int]:
        """Quantos minutos vive cada reserva activa, a contar da criacao."""
        self.cursor.execute(
            "SELECT round(extract(epoch FROM expira_at - criado_at) / 60)::int FROM platform.stock_reservations "
            " WHERE tenant_id = %s AND estado = 'ativa'", (self.tenant,))
        return [x[0] for x in self.cursor.fetchall()]

    def test_a_encomenda_e_a_reserva_levam_o_prazo_da_loja(self) -> None:
        self.assertEqual([self.prazo("transferencia", m) for m in (29, 4321, 90)], [400, 400, 200])
        corpo = self.confirmacao()
        rascunho = {k: corpo[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
        proposta = self.chamar("propose-cart", {**rascunho, "com_meios": True, "com_prazos": True})[1]["valor"]
        self.assertEqual(proposta["prazos"], [
            {"meio": "transferencia", "minutos": 90}, {"meio": "multicaixa_express", "minutos": 1440}])
        self.criar({**corpo, "meio_pagamento": "transferencia"})
        self.assertEqual((self.na_base(), self.reservas()), ([("transferencia", 90)], [90 + FOLGA_MIN]))
        # Mudar a definicao so vale para as seguintes.
        self.assertEqual(self.prazo("transferencia", 60, 1), 200)
        self.assertEqual(self.na_base(), [("transferencia", 90)])

    def test_sem_escolha_da_loja_ficam_as_vinte_e_quatro_horas(self) -> None:
        self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})
        self.assertEqual((self.na_base(), self.reservas()), ([("transferencia", None)], [1440 + FOLGA_MIN]))

    def test_mudar_de_meio_fica_com_o_maior_dos_dois_prazos(self) -> None:
        self.assertEqual([self.prazo("transferencia", 60), self.prazo("multicaixa_express", 4320)], [200, 200])
        encomenda = self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})["orderId"]
        for meio, espera in (("multicaixa_express", 4320), ("transferencia", 4320)):
            corpo = {"order_id": encomenda, "contact_id": self.contacto, "meio": meio}
            self.assertEqual(self.chamar("change-payment-method", corpo)[0], 200)
            self.assertEqual(self.na_base(), [(meio, espera)])

    def test_as_vinte_e_quatro_horas_contam_quando_se_muda(self) -> None:
        self.assertEqual(self.prazo("transferencia", 60), 200)
        encomenda = self.criar({**self.confirmacao(), "meio_pagamento": "transferencia"})["orderId"]
        corpo = {"order_id": encomenda, "contact_id": self.contacto, "meio": "multicaixa_express"}
        self.assertEqual(self.chamar("change-payment-method", corpo)[0], 200)
        self.assertEqual(self.na_base(), [("multicaixa_express", None)])

    def test_dois_toques_e_a_repeticao_depois_do_prazo_dao_uma_so_encomenda(self) -> None:
        self.assertEqual(self.prazo("transferencia", 90), 200)
        corpo = {**self.confirmacao(), "meio_pagamento": "transferencia"}
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            ids = {r["orderId"] for r in fios.map(self.criar, [corpo, corpo])}
        ids.add(self.criar(corpo)["orderId"])
        self.assertEqual((len(ids), self.na_base(), self.reservas()), (1, [("transferencia", 90)], [90 + FOLGA_MIN]))

    def test_o_stock_que_esgotou_desde_o_resumo_nao_deixa_encomenda_nem_reserva(self) -> None:
        corpo = {**self.confirmacao(), "meio_pagamento": "transferencia"}
        self.oferta(stock_quantidade=0)
        self.assertEqual(self.recusa(corpo), "OUT_OF_STOCK")
        self.assertEqual((self.na_base(), self.reservas()), ([], []))
        rascunho = {k: corpo[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
        recusadas = self.chamar("propose-cart", {**rascunho, "recusa_por_linha": True})[1]["valor"]["recusadas"]
        self.assertEqual([(r["sku"], r["erro"]) for r in recusadas], [(SKU, "OUT_OF_STOCK")])


if __name__ == "__main__":
    unittest.main()
