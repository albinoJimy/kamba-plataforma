"""O dono muda a conta bancaria da loja com o codigo do painel, contra o PostgreSQL (KAM-402).

O `conta_bancaria_confirmar` da `0143` escreve um `settings.update` no `audit_log`, que ninguem apaga,
e com ele a `0107` recusa descer. Por isso este ficheiro fica, por ordem alfabetica, depois dos ensaios
de descida desta suite.
"""

from __future__ import annotations

import asyncio
import unittest
import uuid

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.tls import dados_bancarios as banco  # noqa: E402
from tests_agr.test_transferencia_do_cliente import IBAN, Mensagem, _ComCliente


class TestAContaBancaria(_ComCliente):
    CODIGO = "7KQ4M2XD"

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(
            self.semente.execute, "DELETE FROM platform.payment_account_changes WHERE tenant_id = %s", (self.tenant,))
        # Uma conta com IBAN, ou um comprovativo, recusa a descida da `0143` dos ensaios que vem depois.
        self.addCleanup(
            self.semente.execute,
            "UPDATE platform.payment_accounts SET banco = NULL, titular = NULL, iban = NULL WHERE id = %s", (self.conta,))
        self.semente.execute(
            "UPDATE platform.contacts SET papel_mudou_at = now() - interval '2 days' WHERE contact_id = %s", (self.dono,))
        self.semente.execute(
            "INSERT INTO platform.payment_account_changes (tenant_id, banco, titular, iban, codigo_resumo, prazo) "
            "VALUES (%s, 'BFA', 'Loja da Ana', %s, %s, now() + interval '1 hour')",
            (self.tenant, IBAN, banco.resumo(self.CODIGO)))

    def escreve(self, texto: str, contacto: str | None = None, wamid: str | None = None) -> bool:
        m = self.mensagem(contacto=contacto or self.dono)
        m = Mensagem(
            m.tenant_id, m.contact_id, m.conversation_id, wamid or m.wamid,
            persona="cliente" if contacto else "dono")
        self.vistos: list[str] = []

        async def seguinte(_invocacao, visto) -> bool:
            self.vistos.append(visto)
            return False

        porta = banco.PortaDosDadosBancarios(
            lambda: ligacao_mod.ligar("app"), aviso=self.avisos.append, seguinte=seguinte)
        return asyncio.run(porta.escreveu(m, texto))

    def iban(self) -> str | None:
        self.semente.execute("SELECT iban FROM platform.payment_accounts WHERE id = %s", (self.conta,))
        return self.semente.fetchone()[0]

    def test_o_dono_escreve_o_codigo_e_a_conta_muda(self) -> None:
        self.assertTrue(self.escreve("conta 7kq4-m2xd"))
        self.assertEqual((self.iban(), self.vistos), (IBAN, []))
        self.assertIn(IBAN[-4:], self.textos(self.dono)[-1])
        self.assertNotIn(IBAN, self.textos(self.dono)[-1])
        self.escreve(f"CONTA {self.CODIGO}")
        self.assertEqual(self.textos(self.dono)[-1], banco.TEXTOS["repetido"].format(fim=IBAN[-4:]))
        self.addCleanup(
            self.semente.execute, "UPDATE platform.payment_accounts SET estado = 'ativo' WHERE id = %s", (self.conta,))
        self.semente.execute("UPDATE platform.payment_accounts SET estado = 'suspenso' WHERE id = %s", (self.conta,))
        self.escreve(f"CONTA {self.CODIGO}")
        self.assertEqual(self.textos(self.dono)[-1], banco.TEXTOS["sem_conta"])

    def test_quem_nao_e_o_dono_ou_se_engana_no_codigo_nao_muda_nada(self) -> None:
        self.assertFalse(self.escreve(f"CONTA {self.CODIGO}", contacto=self.comprador), "de um cliente, e conversa")
        self.assertTrue(self.escreve("CONTA 2222-2222"))
        self.assertEqual(self.textos(self.dono)[-1], banco.TEXTOS["invalido"])
        self.assertIsNone(self.iban())

    def test_no_chat_do_painel_nao_conta(self) -> None:
        self.assertTrue(self.escreve(f"CONTA {self.CODIGO}", wamid=f"painel.{uuid.uuid4()}"))
        self.assertIsNone(self.iban())
        self.semente.execute(
            "SELECT canal, texto FROM platform.agent_replies WHERE tenant_id = %s AND contact_id = %s "
            "ORDER BY criado_at DESC LIMIT 1", (self.tenant, self.dono))
        self.assertEqual(tuple(self.semente.fetchone()), ("painel", banco.TEXTOS["no_painel"]))

    def test_o_resto_segue_para_a_porta_seguinte(self) -> None:
        for texto in ("conta poupança", "EQUIPA 7KQ4-M2XD", "quanto está na conta?"):
            self.assertFalse(self.escreve(texto))
            self.assertEqual(self.vistos, [texto])


if __name__ == "__main__":
    unittest.main()
