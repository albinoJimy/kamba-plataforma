"""O que esperava pela confirmacao do dono anterior passa para o dono novo, contra o PostgreSQL (KAM-497).

Outro dono e o mesmo dono com outro numero passam pela mesma `definir_dono`, e para a base sao o mesmo caso.

**O nome conta**: deixa encomendas e linhas na `audit_log`, que as descidas dos ensaios desta suite recusam. Tem de
correr depois do ultimo deles.
"""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import confirmacoes as operacao
import ligacao as ligacao_mod
import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.contexto import PERSONA_DONO
from kamba_agr.tls import confirmacoes_paradas as cp
from kamba_agr.tls import dono_novo
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import segunda_pessoa as sp
from kamba_agr.verticais.dono import nos
from tests_agr.test_segunda_pessoa import KZ, VALOR, _ComDuasPessoas


class _ComDonoNovo(_ComDuasPessoas):
    def tearDown(self) -> None:
        # O dono do painel prende o contacto, e a limpeza da base apaga-o.
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = NULL WHERE id = %s", (self.tenant,))
        super().tearDown()

    def trocar(self, para: str | None = None) -> None:
        """A `definir_dono` da troca de telefone, pelo papel que a chama."""
        self.antigo, self.dono = self.dono, para or self.criar_contacto(self.tenant)
        if self.dono not in self.conversas:
            self.conversas[self.dono] = self.conversa(self.dono)
        conexao = ligacao_mod.ligar("identity")
        try:
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            cursor.execute("SELECT platform.definir_dono(%s::uuid, 'troca_de_telefone', true)", (self.dono,))
            conexao.commit()
        finally:
            conexao.close()

    def passar_um_dia(self) -> None:
        """As 24 horas da `0127`, e a volta seguinte do lote. Recua tudo o que ja aconteceu, para a ordem ficar."""
        self.semente.execute(
            "UPDATE platform.contacts SET papel_mudou_at = papel_mudou_at - interval '25 hours' WHERE tenant_id = %s",
            (self.tenant,))
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = criado_at - interval '25 hours' WHERE tenant_id = %s",
            (self.tenant,))
        self.correr_o_lote()

    def correr_o_lote(self) -> None:
        conexao = ligacao_mod.ligar("batch")
        try:
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            cursor.execute("SELECT platform.confirmador_do_dono()")
            conexao.commit()
        finally:
            conexao.close()

    def avisos(self, quem: str | None = None) -> int:
        return pm.entregar_avisos(self.app, self.tenant, quem or self.dono, self.agora)



class _Passos(_ComDonoNovo):
    def pendentes(self, quem: str) -> list[str]:
        lidas = pm.pendentes(self.app, self.tenant, quem, self.agora, incompletos=self.incompletos)
        return [p.numero_publico for p in lidas]

    def directo(self, quem: str) -> pm.Confirmacao:
        """A base, sem passar pela lista: e o que chega de uma leitura feita antes da troca."""
        return sp.confirmar_pelo_dono(
            self.app, self.tenant, quem, pm.Pendente(None, self.cobranca, self.numero), f"wamid.{quem}", VALOR,
            self.agora, numerario_ligado=True, incompletos=self.incompletos)

    def pedidos(self, quem: str) -> int:
        return sum(self.numero in t for t in self.textos(quem))

    def accao(self) -> tuple[str, str]:
        self.semente.execute(
            "SELECT contact_id::text, estado FROM platform.owner_actions WHERE tenant_id = %s", (self.tenant,))
        return tuple(self.semente.fetchone())


class TestODonoNovoTrataOQueEsperava(_Passos):
    def test_recebe_o_aviso_uma_vez_sem_o_valor_e_confirma(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self._declarar("wamid.paguei")
        self.assertEqual(self.pedidos(self.dono), 1)
        self.trocar()
        self.passar_um_dia()
        self.assertEqual((self.avisos(), self.avisos()), (1, 0))
        self.assertEqual((self.pedidos(self.dono), self.pedidos(self.antigo)), (1, 1))
        self.assertNotIn(str(KZ), " ".join(self.textos(self.dono)))
        self.assertEqual((self.pendentes(self.dono), self.pendentes(self.antigo)), ([self.numero], []))
        self.assertEqual((self.dono_confirma().decisao, self.estado()), ("confirma", "paga"))
        # A accao fecha-se, em nome de quem a tinha.
        self.assertEqual(self.accao(), (self.antigo, "confirmada"))

    def test_com_os_incompletos_e_o_mesmo(self) -> None:
        self.incompletos = True
        self.test_recebe_o_aviso_uma_vez_sem_o_valor_e_confirma()

    def test_o_aviso_que_nao_tinha_saido_sai_uma_vez(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            "window_expires_at = now() - interval '1 hour' WHERE id = %s",
            (self.conversa_do_dono,))
        self._declarar("wamid.paguei")
        self.trocar()
        self.passar_um_dia()
        self.assertEqual((self.avisos(), self.avisos()), (1, 0))

    def test_a_declaracao_seguinte_do_cliente_nao_repete_o_aviso(self) -> None:
        self._declarar("wamid.paguei")
        self.trocar()
        self.passar_um_dia()
        self.assertEqual(self.dono_confirma(VALOR - 100).decisao, "rejeita")
        self._declarar("wamid.paguei-outra-vez")
        self.assertEqual(self.pedidos(self.dono), 1)
        self.assertEqual(self.avisos(), 0)

    def test_em_numerario_o_pedido_e_a_accao_sao_dele(self) -> None:
        cobranca, numero = self.em_numerario()
        self.trocar()
        self.passar_um_dia()
        alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
        self.assertEqual(self.dono_confirma(pendente=alvo).decisao, "exige_segunda")
        self.assertTrue(self.escreve(f"{numero} {KZ}"))
        self.assertEqual(self.estado(cobranca), "paga")

    def test_duas_trocas_seguidas(self) -> None:
        self._declarar("wamid.paguei")
        primeiro = self.dono
        self.trocar()
        do_meio = self.dono
        self.passar_um_dia()
        self.assertEqual(self.avisos(), 1)
        self.trocar()
        self.passar_um_dia()
        self.assertEqual((self.avisos(), self.avisos()), (1, 0))
        self.assertEqual([self.pedidos(q) for q in (primeiro, do_meio, self.dono)], [1, 1, 1])
        self.assertEqual([self.pendentes(q) for q in (primeiro, do_meio)], [[], []])

    def test_quem_nao_e_o_dono_nao_ve_nada(self) -> None:
        self._declarar("wamid.paguei")
        self.trocar()
        self.passar_um_dia()
        self.assertEqual((self.pendentes(self.segundo), self.avisos(self.segundo)), ([], 0))


class TestNoPrimeiroDia(_Passos):
    def setUp(self) -> None:
        super().setUp()
        self._declarar("wamid.paguei")
        self.trocar()
        self.correr_o_lote()

    def responde(self, texto: str) -> str:
        porta = pm.PortaDePagamentoManual(lambda: ligacao_mod.ligar("app"), incompletos=self.incompletos, numerario=True)
        estado = {"tenant_id": self.tenant, "contact_id": self.dono, "turn_id": f"wamid.{texto}", "messages": [],
                  "persona": PERSONA_DONO}
        original, nos._texto_do_cliente = nos._texto_do_cliente, lambda _e: texto
        try:
            return asyncio.run(nos._confirmar_pagamento(SimpleNamespace(pagamentos_manuais=porta), estado))["draft"]["texto"]
        finally:
            nos._texto_do_cliente = original

    def test_tentar_nao_mexe_no_pagamento_e_a_resposta_diz_quando(self) -> None:
        for self.incompletos in (False, True):
            for texto in (f"{self.numero} {KZ}", str(KZ), "não recebi", "recebi"):
                with self.subTest(texto=texto, incompletos=self.incompletos):
                    self.assertEqual(self.responde(texto), dono_novo.EM_ESPERA)
        # Pela base directamente, que e o caminho do painel.
        feita = self.directo(self.dono)
        self.assertEqual((feita.decisao, feita.motivo), ("rejeita", dono_novo.MOTIVO))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual([f[0] for f in self.fases(self.cobranca)], ["declaracao_cliente"])

    def test_o_aviso_espera_com_ele(self) -> None:
        motivos: list[str] = []
        self.assertEqual(pm.entregar_avisos(self.app, self.tenant, self.dono, self.agora, 10, motivos.append), 0)
        self.assertEqual(motivos, [dono_novo.MOTIVO])
        self.passar_um_dia()
        self.assertEqual(self.avisos(), 1)

    def test_a_segunda_pessoa_continua_registada_e_nao_fica_a_espera(self) -> None:
        self.semente.execute(
            "SELECT ativo, pode_segunda_aprovacao FROM platform.payment_confirmers WHERE contact_id = %s", (self.segundo,))
        self.assertEqual(list(self.semente.fetchone()), [True, True])
        with ligacao_mod.ligar("app") as conexao:
            self.assertFalse(dono_novo.ler(conexao, self.tenant, self.segundo))
            self.assertTrue(dono_novo.ler(conexao, self.tenant, self.dono))


class TestOAntigoDeixaDeContar(_Passos):
    def test_perde_o_poder_na_troca_sem_esperar_pelo_lote(self) -> None:
        self._declarar("wamid.paguei")
        self.trocar()
        self.assertEqual(self.directo(self.antigo).motivo, "sem_confirmador")
        self.assertNotEqual(self.estado(), "paga")

    def test_a_primeira_dele_nao_fecha_o_pagamento(self) -> None:
        self.assertEqual(self.primeira().segunda, sp.AVISADA)
        self.trocar()
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA), 1)
        self.assertEqual(self.estado(), "pendente_confirmacao")
        # Ficou escrita, e o dono novo da outra.
        self.assertEqual([f[0] for f in self.fases(self.cobranca)], ["declaracao_cliente", "confirmacao"])
        self.passar_um_dia()
        self.assertEqual(self.avisos(), 1)
        self.assertEqual(self.dono_confirma().segunda, sp.AVISADA)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_quem_volta_a_ser_dono_da_outra(self) -> None:
        self.primeira()
        primeiro = self.dono
        self.trocar()
        self.trocar(primeiro)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.passar_um_dia()
        self.assertEqual(self.dono_confirma().decisao, "exige_segunda")
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_um_pagamento_fechado_nao_muda(self) -> None:
        self.primeira()
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.trocar()
        self.passar_um_dia()
        self.assertEqual((self.estado(), self.avisos(), self.pendentes(self.dono)), ("paga", 0, []))

    def test_a_loja_parada_continua_parada(self) -> None:
        self._declarar("wamid.paguei")
        conexao = ligacao_mod.ligar("batch")
        try:
            operacao.suspender(conexao.cursor(), self.tenant, None, "whatsapp roubado", "ana")
            conexao.commit()
        finally:
            conexao.close()
        self.trocar()
        self.passar_um_dia()
        self.assertEqual(self.avisos(), 0)
        self.assertEqual(self.dono_confirma().motivo, cp.MOTIVO)
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_a_confirmacao_do_antigo_espera_pela_troca_a_meio(self) -> None:
        """Sem a tranca, a confirmacao que entra entre a troca e o `COMMIT` lia-o ainda activo e contava."""
        self._declarar("wamid.paguei")
        antigo, novo = self.dono, self.criar_contacto(self.tenant)
        troca, dele = ligacao_mod.ligar("identity"), ligacao_mod.ligar("app")
        try:
            cursor = troca.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            cursor.execute("SELECT platform.definir_dono(%s::uuid, 'troca_de_telefone', true)", (novo,))
            feitas: list[pm.Confirmacao] = []
            fio = threading.Thread(target=lambda: feitas.append(sp.confirmar_pelo_dono(
                dele, self.tenant, antigo, pm.Pendente(None, self.cobranca, self.numero), "wamid.corrida", VALOR,
                self.agora)))
            fio.start()
            fio.join(1)
            self.assertTrue(fio.is_alive(), "a confirmacao tem de esperar")
            troca.commit()
            fio.join(20)
            self.assertEqual([f.motivo for f in feitas], ["sem_confirmador"])
        finally:
            troca.close()
            dele.close()
