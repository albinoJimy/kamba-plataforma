"""O guiao da medicao do numerario (`tools/k3s_staging/numerario.py`) contra a base, com o COM de producao (KAM-401).

O que se finge e o mesmo de `test_medicao_do_pagamento.py`, e mais o PAY que expira e o COM que consome o evento e solta a
unidade reservada. A loja so tem uma, como basta: a segunda encomenda usa a que a primeira soltou.
"""

from __future__ import annotations

import uuid

from tests_entrada.test_medicao_do_pagamento import Falhou, MedicaoNaBase

from k3s_staging import numerario, pagamento
from kamba_agr.eventos import handlers
from kamba_agr.validador.normalizacao import kz_display
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_CONSULTA

#: O que o PAY tira ao relogio antes de expirar, e o que a loja respondeu ha pouco.
VENCIDA = (
    "SELECT id FROM platform.payment_charges WHERE id = %s AND estado = 'emitida' "
    "AND valid_until < now() - interval '15 minutes' AND NOT platform.cobranca_manual_em_conversa(id)"
)

SOLTA = (
    "UPDATE platform.stock_reservations SET estado = 'libertada', version = version + 1, libertada_at = now(), "
    "motivo = 'expirada' WHERE order_id = v.id AND estado = 'ativa'; "
    "UPDATE platform.offer_terms SET stock_reservada = stock_reservada - 1 WHERE tenant_id = v.tenant_id;"
)


class TestMedicaoDoNumerario(MedicaoNaBase):
    guiao = pagamento.MEDICAO + "\nTELEFONE = None\n" + numerario.MEDICAO
    entrada = "medir_o_numerario"

    def cobrar(self, meio: str) -> None:
        super().cobrar(meio)
        self.passar("criada", "aguarda_pagamento")
        self.por_sair[-1] += f"\n{handlers.TEXTO_DO_PRAZO} 25/12"

    def receber(self, mensagem: dict) -> None:
        if mensagem["type"] == "text" and "paguei" in mensagem["text"]["body"]:
            self.dizer(f"Pedido {self.numero()}\n{TEXTOS_DA_CONSULTA['prazo_passou']}", "falar_com_humano")
            return
        super().receber(mensagem)

    def numero(self) -> str:
        self.cursor.execute(
            "SELECT numero_publico FROM platform.orders_mirror WHERE tenant_id = %s ORDER BY criado_at DESC LIMIT 1", (self.tenant,))
        return self.cursor.fetchone()[0]

    def passar(self, de: str, para: str, e_mais: str = "") -> None:
        """O que o COM faz ao evento do PAY: a encomenda e o registo dela, na mesma transaccao."""
        self.cursor.execute(
            "DO $$ DECLARE v platform.orders_mirror; BEGIN "
            f"UPDATE platform.orders_mirror SET estado = '{para}', version = version + 1 "
            f" WHERE id = '{self.encomenda['orderId']}' RETURNING * INTO v; "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) "
            f" VALUES (v.tenant_id, v.id, '{de}', '{para}', v.version, 'ensaio', 'sistema'); {e_mais} END $$")

    def sql(self, texto: str) -> list[list[str]]:
        if "q:passa-o-prazo" in texto:
            self.cursor.execute(texto)
            self.cursor.execute(VENCIDA, (self.cobranca,))
            if self.cursor.fetchone() is not None and self.expira:
                self.facto(self.cobranca, "cobranca_expirada")
                self.passar("aguarda_pagamento", "expirada", SOLTA)
                self.encomenda, self.cobranca, self.tentativa = None, None, 0
            return []
        linhas = super().sql(texto)
        if "q:recebido" in texto and linhas and linhas[0][0] == "paga":
            self.paga = True
            self.por_evento(handlers.TEXTO_DO_PAGO.format(numero_publico=self.numero(), valor=kz_display(self.total)))
        if "q:ultima" in texto and self.paga:
            linhas[0][2] = "paga"  # a encomenda so passa a `paga` por um evento consumido, e o consumidor nao corre aqui
        if "q:do-telefone" in texto and self.paga:
            linhas[0][1] = "paga"
        return linhas

    def setUp(self) -> None:
        super().setUp()
        self.expira, self.paga = True, False

    def test_mede_inteira_e_repoe(self) -> None:
        self.medir()
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertLessEqual({"as flags", "diz ate quando", "expira e solta o stock", "o paguei tardio", "o valor errado",
                              "o dono confirma", "a encomenda paga", "o aviso de pago", "reposicao"}, set(self.passos))
        self.assertEqual((self.do_numerario()["valor"], self.do_numerario()["daLoja"]), (False, False))
        self.cursor.execute("SELECT estado FROM platform.payment_charges WHERE tenant_id = %s ORDER BY criado_at", (self.tenant,))
        self.assertEqual([x[0] for x in self.cursor.fetchall()], ["expirada", "paga"])

    def test_um_pay_que_nao_expira_reprova_e_repoe(self) -> None:
        self.expira = False
        with self.assertRaises(Falhou):
            self.medir()
        self.assertFalse(self.passos["expira e solta o stock"])
        self.assertEqual((self.do_numerario()["valor"], self.do_numerario()["daLoja"]), (False, False))

    def test_sem_confirmador_reprova(self) -> None:
        self.cursor.execute("DELETE FROM platform.payment_confirmers WHERE tenant_id = %s", (self.tenant,))
        with self.assertRaises(Falhou):
            self.medir()
        self.assertFalse(self.passos["o valor errado"])

    # ---------------------------------------- com o telefone do dono

    def parte(self, qual: str) -> None:
        self.guiao = type(self).guiao.replace("TELEFONE = None", f"TELEFONE = {qual!r}")
        self.medir()

    def o_dono_escreveu(self, ha: str) -> None:
        self.cursor.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.dono,))
        self.cursor.execute(
            "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) "
            "SELECT tenant_id, %s, id, 'whatsapp', 'ola', now() - %s::interval FROM platform.conversations WHERE tenant_id = %s",
            (self.dono, ha, self.tenant))

    def o_dono_confirma(self, *a_mais: int, mensagem: str = "wamid") -> None:
        for minor in a_mais:
            self.cursor.execute(
                "SELECT n.* FROM set_config('app.tenant_id', %s, false), platform.payment_charges c, "
                "LATERAL platform.numerario_receber(c.id, %s, %s, c.amount_minor + %s) n WHERE c.id = %s",
                (self.tenant, self.dono, f"{mensagem}-{uuid.uuid4().hex}", minor, self.cobranca))

    def test_o_pedido_do_telefone_fica_por_pagar_e_a_loja_como_estava(self) -> None:
        self.o_dono_escreveu("1 minute")
        self.parte("preparar")
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertLessEqual({"o dono escreveu agora", "sem segunda pessoa", "para o dono escrever", "reposicao"}, set(self.passos))
        self.assertNotIn("o dono confirma", self.passos)
        self.cursor.execute("SELECT estado FROM platform.payment_charges WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.cursor.fetchall(), (["emitida"],))

    def test_sem_mensagem_recente_do_dono_nao_cria_pedido(self) -> None:
        self.o_dono_escreveu("20 minutes")
        with self.assertRaises(Falhou):
            self.parte("preparar")
        self.assertFalse(self.passos["o dono escreveu agora"])
        self.assertIsNone(self.encomenda)

    def test_confere_o_que_o_dono_escreveu(self) -> None:
        self.o_dono_escreveu("1 minute")
        self.parte("preparar")
        self.o_dono_confirma(100, 0)
        self.paga = True
        self.parte("conferir")
        self.assertTrue(self.passos["o dono confirmou no telefone"])

    def test_o_que_a_medicao_confirmou_nao_conta_como_telefone(self) -> None:
        self.o_dono_escreveu("1 minute")
        self.parte("preparar")
        self.o_dono_confirma(100, 0, mensagem="medicao-401")
        self.paga = True
        with self.assertRaises(Falhou):
            self.parte("conferir")
