"""O dono sabe o que a KAMBA decidiu de um pagamento retido, contra o PostgreSQL (KAM-433).

Quem decide e a `retido_decidir`, medida no `tests_pagamentos/test_retidos.py`; aqui mede-se o que o
dono ouve quando escreve, e o pedido a segunda pessoa que a libertacao deixa em falta.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import ligacao as ligacao_mod
import retidos as operacao
from kamba_agr.contexto import PERSONA_DONO
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import retidos
from kamba_agr.tls import segunda_pessoa as sp
from tests_agr.test_segunda_pessoa import KZ, VALOR, _ComDuasPessoas


class TestODonoOuveOQueAKambaDecidiu(_ComDuasPessoas):
    def reter(self, limiar: int) -> None:
        """O dono confirma e o limite diario retem."""
        self.dar_limites(self.tenant, manual_dupla_acima_minor=limiar, manual_daily_max_minor=VALOR - 1)
        self._declarar("wamid.paguei")
        self.assertEqual(self.dono_confirma().decisao, "retem")

    def decidir(self, decisao: str, cobranca: str | None = None) -> None:
        self.semente.execute(
            "SELECT id::text FROM platform.manual_confirmations WHERE charge_id = %s AND decisao = 'retem' "
            "ORDER BY criado_at DESC LIMIT 1", (cobranca or self.cobranca,))
        retida = self.semente.fetchone()[0]
        for quem in ("ana", "rui")[: 2 if decisao == "liberta" else 1]:
            conexao = ligacao_mod.ligar("batch")
            try:
                operacao.decidir(conexao.cursor(), retida, decisao, "visto no extracto", quem)
                conexao.commit()
            finally:
                conexao.close()

    def entregar(self) -> int:
        return retidos.entregar(self.app, self.tenant, self.agora, lambda _m: None)

    def test_libertado_e_pago_diz_se_uma_vez(self) -> None:
        self.reter(limiar=VALOR)
        self.decidir("liberta")
        self.assertEqual((self.entregar(), self.entregar()), (1, 0))
        self.assertEqual(self.dito(self.dono, retidos.LIBERTADO), 1)

    def test_o_que_ja_se_disse_nao_tapa_o_que_falta(self) -> None:
        for _ in range(11):
            encomenda = self.criar_encomenda(self.tenant, total_minor=VALOR)
            cobranca = self.criar_cobranca(
                self.tenant, self.conta, provider="manual", metodo="manual", order_id=encomenda, amount_minor=VALOR)
            self.semente.execute(
                "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, "
                "canal_msg_id, valor_bate, motivo, decisao) VALUES (%s, %s, 'rejeicao', %s, %s, true, "
                "'recusado_pela_kamba', 'rejeita')", (self.tenant, cobranca, self.dono, f"retido:{cobranca}"))
        # O `LIMIT` e de dez por mensagem do dono: a que sobra sai na seguinte.
        self.assertEqual([self.entregar() for _ in range(3)], [10, 1, 0])

    def test_libertado_acima_do_limiar_pede_a_segunda_pessoa_e_ela_paga(self) -> None:
        self.reter(limiar=VALOR - 1)
        self.decidir("liberta")
        self.assertEqual((self.entregar(), self.entregar()), (1, 0))
        self.assertEqual(self.dito(self.dono, sp.AO_DONO[sp.AVISADA]), 1)
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=VALOR * 10)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_o_da_segunda_pessoa_libertado_diz_se_uma_vez_so(self) -> None:
        self.primeira()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=VALOR - 1)
        self.escreve(f"{self.numero} {KZ}")
        self.decidir("liberta")
        self.assertEqual(self.estado(), "paga")
        self.assertEqual(sp.entregar_desfechos(self.app, self.tenant, self.dono, self.agora), 1)
        self.assertEqual(self.entregar(), 0)

    def test_recusado_diz_se_e_deixa_de_valer_quando_o_cliente_volta_a_dizer_que_pagou(self) -> None:
        self.reter(limiar=VALOR)
        self.decidir("recusa")
        self.assertEqual(self.entregar(), 1)
        self.assertEqual(self.dito(self.dono, retidos.RECUSADO), 1)
        self._declarar("wamid.outra-vez")
        self.assertEqual(self.dono_confirma().decisao, "retem")
        self.decidir("recusa")
        self._declarar("wamid.terceira")
        self.assertEqual(self.entregar(), 0)

    def test_em_numerario_a_recusa_fecha_a_ronda_e_o_dono_volta_a_poder_confirmar(self) -> None:
        cobranca, numero = self.em_numerario()
        pendente = pm.Pendente(None, cobranca, numero, True)
        self.assertEqual(self.dono_confirma(pendente=pendente).decisao, "exige_segunda")
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=VALOR - 1)
        self.escreve(f"{numero} {KZ}")
        self.decidir("recusa", cobranca)
        self.assertEqual(self.entregar(), 1)
        self.assertEqual(self.dito(self.dono, retidos.RECUSADO_EM_NUMERARIO, numero), 1)
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        de_novo = self.dono_confirma(pendente=pendente)
        self.assertEqual((de_novo.decisao, de_novo.repetida), ("exige_segunda", False))
        self.assertTrue(self.escreve(f"{numero} {KZ}"))
        self.assertEqual(self.estado(cobranca), "paga")

    def test_a_porta_so_le_quando_e_o_dono_e_uma_falha_nao_lhe_custa_a_mensagem(self) -> None:
        falhas: list[str] = []

        class Porta:
            _aviso_ao_dono = staticmethod(lambda _m: None)
            _aviso = staticmethod(falhas.append)
            _relogio = staticmethod(lambda: self.agora)
            _com_ligacao = staticmethod(lambda funcao, *a: funcao(self.app, *a))

            async def ao_dono_escrever(self, _invocacao: object) -> int:
                return 2

        self.reter(limiar=VALOR)
        self.decidir("liberta")
        porta = retidos.PortaComRetidos(Porta())
        ditas = [
            asyncio.run(porta.ao_dono_escrever(SimpleNamespace(tenant_id=t, contact_id=self.dono, persona=p)))
            for t, p in ((self.tenant, "cliente"), (self.tenant, PERSONA_DONO), ("nao-e-uuid", PERSONA_DONO))
        ]
        self.assertEqual((ditas, falhas), ([2, 3, 2], ["retidos_aviso_falhou"]))
