"""A fila de lembretes contra a base, com os processos de producao (KAM-438).

Cada operacao e um **processo que nasce e morre**: quem marca e o
`servicosComPortasReais` do COM (pelo `services/com/tests/marcacoes_runner.ts`, que o
modulo ainda nao tem rota), e quem envia e o `src/lembretes/varrer.ts` do *job*. Entre
os dois nao ha memoria nenhuma, so a base: e o que a fila em memoria nao fazia.

O que se mede aqui e ate a `agent_replies`. Dai para a Meta vai o consumidor
`outbound`, com os ensaios dele (`packages/core-ts/tests_bd/resposta.bd.test.ts`), que
incluem o da validade.

As horas empurram-se na base (`vencer`), e nao se espera por elas.
"""

from __future__ import annotations

import datetime
import json
import threading
import time
import uuid

from tests import factories
from tests_entrada import node
from tests_servicos.base import DURACAO_MIN, ComAgenda, prazo_do_hold
from tests_servicos.consultas import SQL_CRIAR_HOLD

LUANDA = datetime.timezone(datetime.timedelta(hours=1))
PRAZO = 60


def daqui_a(horas: float) -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0) + datetime.timedelta(hours=horas)


class ComLembretes(ComAgenda):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar_mensagens)
        self.semente.execute(
            "INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde) "
            "SELECT 'v-lembretes', 'transacao', 'Aviso de ensaio', decode(repeat('ab', 32), 'hex'), now() - interval '1 day' "
            " WHERE NOT EXISTS (SELECT 1 FROM platform.consent_texts WHERE purpose = 'transacao')")
        self.nova_loja()

    def nova_loja(self) -> None:
        """Uma loja activa com agenda, e um cliente que consentiu e acabou de escrever."""
        self.tenant, self.servico, self.recurso = self.criar_agenda()
        self.dar_entitlement(self.tenant, 100)
        self.sem_triggers("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.canal = factories.canal(self.semente, self.tenant, estado="ativo")
        self.contacto = factories.contacto(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, 'bot', now(), now() + interval '24 hours') RETURNING id::text",
            (self.tenant, self.contacto, self.canal))
        self.conversa = self.semente.fetchone()[0]
        self.consentir("transacao", True)

    def _limpar_mensagens(self) -> None:
        for tabela in ("reminders", "agent_replies", "events_outbox", "tenant_settings", "consent_event",
                       "message_templates", "conversations"):
            for tenant in self._tenants:
                self.semente.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
                self.sem_triggers(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
        for tenant in self._tenants:
            for tabela in ("servicos.bookings", "platform.contacts", "platform.tenant_channels"):
                self.semente.execute(f"DELETE FROM {tabela} WHERE tenant_id = %s", (tenant,))

    # ------------------------------------------------------------- sementes

    def sem_triggers(self, sql: str, args: tuple) -> None:
        """So para semear e limpar: activar sem os contratos, e apagar o que so se acrescenta."""
        self.semente.execute("SET session_replication_role = replica")
        try:
            self.semente.execute(sql, args)
        finally:
            self.semente.execute("RESET session_replication_role")

    def consentir(self, finalidade: str, aceite: bool) -> None:
        self.semente.execute(
            "INSERT INTO platform.consent_event (tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash) "
            "SELECT %s, %s, %s, coalesce((SELECT version FROM platform.consent_texts WHERE purpose = 'transacao' "
            "   ORDER BY vigente_desde DESC LIMIT 1), 'v1'), %s, 'whatsapp', decode(%s, 'hex')",
            (self.tenant, self.contacto, finalidade, aceite, uuid.uuid4().hex * 2))

    def definir(self, chave: str, valor: object) -> None:
        self.semente.execute(
            "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
            "VALUES (%s, %s, 1, %s::jsonb, 'owner', 'dono-1')", (self.tenant, chave, json.dumps(valor)))

    def aprovar_template(self, estado: str = "approved") -> None:
        self.semente.execute(
            "INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) "
            "VALUES (%s, 'lembrete_marcacao', 'pt_PT', 'utility', %s, 'kam438')", (self.tenant, estado))

    def fechar_janela(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            " window_expires_at = now() - interval '1 hour' WHERE id = %s", (self.conversa,))

    def hold(self, inicio: datetime.datetime) -> str:
        cursor = self.cursor_app(self.tenant)
        cursor.execute(SQL_CRIAR_HOLD, (
            self.tenant, self.contacto, self.servico, self.recurso, f"slot-{uuid.uuid4().hex}",
            inicio, inicio + datetime.timedelta(minutes=DURACAO_MIN), prazo_do_hold()))
        cursor.fetchall()
        cursor.connection.commit()
        self.semente.execute(
            "SELECT hold_id::text FROM servicos.bookings WHERE tenant_id = %s AND inicio_at = %s", (self.tenant, inicio))
        return self.semente.fetchone()[0]

    def marcar(self, inicio: datetime.datetime, ligada: bool = True) -> dict:
        """Prende e confirma, e devolve a `Confirmacao` do modulo."""
        return self.operar("confirmar", self.hold(inicio), ligada=ligada)

    # ------------------------------------------------------------ processos

    def correr(self, guiao: str, extra: dict[str, str]):
        processo = node.lancar("services/com", guiao, {
            "KAMBA_COM_DB_URL": node.url_da_base("app"),
            "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
            "KAMBA_LEMBRETES": "ligada",
            "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "KAMBA_ENV": "dev",
            **extra,
        }, "lembretes")
        self.addCleanup(lambda: processo.vivo() and processo.parar())
        return processo

    def acabar(self, processo) -> list[dict]:
        limite = time.monotonic() + PRAZO
        while processo.vivo():
            self.assertLess(time.monotonic(), limite, processo.diagnostico())
            time.sleep(0.05)
        linhas = []
        for linha in processo.texto().splitlines():
            if linha.startswith("{"):
                linhas.append(json.loads(linha))
        self.assertTrue(linhas, processo.diagnostico())
        return linhas

    def operar(self, operacao: str, ident: str, slot: dict | None = None, ligada: bool = True) -> dict:
        pedido = {"operacao": operacao, "tenantId": self.tenant, "contactId": self.contacto, "id": ident}
        if slot is not None:
            pedido["slot"] = slot
        extra = {"KAMBA_ENSAIO": json.dumps(pedido)}
        if not ligada:
            extra["KAMBA_LEMBRETES"] = ""
        resposta = self.acabar(self.correr("tests/marcacoes_runner.ts", extra))[-1]
        self.assertEqual(resposta.get("tipo"), "ok", resposta)
        return resposta["valor"]

    def volta(self) -> list[dict]:
        """Uma volta do *job*: as linhas do registo que sao deste tenant."""
        return [x for x in self.acabar(self.correr("src/lembretes/varrer.ts", {})) if x.get("tenant_id") == self.tenant]

    # --------------------------------------------------------------- a base

    def lembretes(self) -> list[tuple]:
        self.semente.execute(
            "SELECT estado, motivo, enviar_at, referencia_id::text FROM platform.reminders "
            " WHERE tenant_id = %s ORDER BY criado_at", (self.tenant,))
        return [tuple(x) for x in self.semente.fetchall()]

    def respostas(self) -> list[tuple]:
        self.semente.execute(
            "SELECT chave, texto, template_nome, validade_ate FROM platform.agent_replies WHERE tenant_id = %s ORDER BY criado_at",
            (self.tenant,))
        return [tuple(x) for x in self.semente.fetchall()]

    def vencer(self, atraso_min: int = 0) -> None:
        """Chega a hora de todos os lembretes por enviar desta loja."""
        self.semente.execute(
            "UPDATE platform.reminders SET enviar_at = now() - make_interval(mins => %s), "
            " proxima_at = now() - make_interval(mins => %s) WHERE tenant_id = %s AND estado = 'pendente'",
            (atraso_min, atraso_min, self.tenant))


class TestMarcar(ComLembretes):
    def test_confirmar_marca_com_a_antecedencia_da_loja_e_diz_que_vai_avisar(self) -> None:
        self.definir("lembretes.marcacao_antecedencia_h", 6)
        inicio = daqui_a(50)
        self.aprovar_template()
        confirmada = self.marcar(inicio)
        self.assertIs(confirmada["lembrete"], True)
        [(estado, motivo, enviar_at, referencia)] = self.lembretes()
        self.assertEqual((estado, motivo), ("pendente", None))
        self.assertEqual(enviar_at, inicio - datetime.timedelta(hours=6))
        self.assertEqual(referencia, confirmada["marcacao"]["bookingId"])

    def test_nao_promete_o_que_nao_sabe_enviar(self) -> None:
        """Sem *template* aprovado e com a janela a fechar antes, marca-se e nao se promete."""
        self.assertIs(self.marcar(daqui_a(60))["lembrete"], False)
        self.assertEqual(len(self.lembretes()), 1)
        self.aprovar_template("pending")
        self.assertIs(self.marcar(daqui_a(62))["lembrete"], False)

    def test_com_a_janela_aberta_a_hora_do_lembrete_promete_sem_template(self) -> None:
        self.definir("lembretes.marcacao_antecedencia_h", 2)
        self.assertIs(self.marcar(daqui_a(5))["lembrete"], True)

    def test_nao_promete_o_que_os_portoes_iam_recusar(self) -> None:
        """Com *template* aprovado: o consentimento, o canal, a loja que desligou, e o que ja saiu."""
        self.aprovar_template()
        horas = iter(range(40, 90, 3))
        promete = lambda: self.marcar(daqui_a(next(horas)))["lembrete"]  # noqa: E731
        self.assertIs(promete(), True)
        self.consentir("transacao", False)
        self.assertIs(promete(), False)
        self.consentir("transacao", True)
        self.sem_triggers("UPDATE platform.tenant_channels SET estado = 'restrito' WHERE id = %s", (self.canal,))
        self.assertIs(promete(), False)
        self.sem_triggers("UPDATE platform.tenant_channels SET estado = 'ativo' WHERE id = %s", (self.canal,))
        hold = self.hold(daqui_a(next(horas)))
        self.assertIs(self.operar("confirmar", hold)["lembrete"], True)
        self.definir("lembretes.marcacao", False)
        self.assertIs(self.operar("confirmar", hold)["lembrete"], False, "a repeticao depois de a loja desligar")

    def test_quem_marca_dentro_da_antecedencia_recebe_o_lembrete_logo_e_nao_leva_promessa(self) -> None:
        self.aprovar_template()
        self.assertIs(self.marcar(daqui_a(5))["lembrete"], False)
        self.assertEqual([x["outcome"] for x in self.volta()], ["lembrete_emitido"])

    def test_a_loja_que_os_desligou_e_a_flag_desligada_nao_marcam_nem_prometem(self) -> None:
        self.assertIs(self.marcar(daqui_a(5), ligada=False)["lembrete"], False)
        self.definir("lembretes.marcacao", False)
        self.assertIs(self.marcar(daqui_a(7))["lembrete"], False)
        self.assertEqual(self.lembretes(), [])


class TestEnviar(ComLembretes):
    def test_feliz_sai_uma_vez_depois_de_o_processo_que_marcou_ter_morrido(self) -> None:
        """O criterio 1 e o caso do reinicio: quem marcou ja nao existe quando a hora chega."""
        self.aprovar_template()
        inicio = daqui_a(30)
        booking = self.marcar(inicio)["marcacao"]["bookingId"]
        self.assertEqual(self.volta(), [], "antes da hora nao sai nada")
        self.vencer()
        [linha] = self.volta()
        self.assertEqual(linha["outcome"], "lembrete_emitido", linha)
        [(chave, texto, template, validade)] = self.respostas()
        self.assertEqual(chave, f"{booking}:reminder:T-24h")
        self.assertIsNone(template, "com a janela aberta vai texto livre")
        self.assertIn("Lembrete: tem marcação de", texto)
        self.assertEqual(validade, inicio - datetime.timedelta(minutes=15))
        self.assertEqual(self.lembretes()[0][0], "emitido")
        self.assertEqual(self.volta(), [], "a volta seguinte nao encontra nada")
        self.assertEqual(len(self.respostas()), 1)
        self.semente.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'agent.replied'", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], 1)

    def test_a_hora_que_o_cliente_le_e_a_de_luanda(self) -> None:
        """Meia-noite e meia em Luanda e 23h30 UTC da vespera."""
        dia = (datetime.datetime.now(LUANDA) + datetime.timedelta(days=2)).date()
        self.marcar(datetime.datetime.combine(dia, datetime.time(0, 30), LUANDA))
        self.vencer()
        self.volta()
        texto = self.respostas()[0][1]
        self.assertIn("00:30", texto)
        self.assertIn(f"{dia.day} de ", texto)

    def test_janela_fechada_so_sai_por_template_aprovado(self) -> None:
        self.marcar(daqui_a(30))
        self.fechar_janela()
        self.vencer()
        [linha] = self.volta()
        self.assertEqual((linha["outcome"], linha["error_code"]), ("lembrete_adiado", "template_not_approved"))
        self.assertEqual(self.lembretes()[0][:2], ("pendente", "TEMPLATE_NOT_APPROVED"))
        self.assertEqual(self.respostas(), [])
        self.aprovar_template()
        self.vencer()
        self.volta()
        self.assertEqual(self.respostas()[0][2], "lembrete_marcacao")

    def test_parar_pausa_e_pessoa_nao_deixam_sair_e_o_motivo_fica(self) -> None:
        self.marcar(daqui_a(30))
        for modo, motivo in (("pausada", "CONVERSA_PAUSADA"), ("humano", "CONVERSA_COM_PESSOA")):
            self.semente.execute("UPDATE platform.conversations SET mode = %s WHERE id = %s", (modo, self.conversa))
            self.vencer()
            self.volta()
            self.assertEqual(self.lembretes()[0][:2], ("pendente", motivo))
        self.semente.execute("UPDATE platform.conversations SET mode = 'pausada' WHERE id = %s", (self.conversa,))
        self.consentir("marketing", False)
        self.vencer()
        self.volta()
        self.assertEqual(self.lembretes()[0][:2], ("pendente", "CONTACTO_PAROU"))
        self.assertEqual(self.respostas(), [])

    def test_sem_consentimento_nao_sai(self) -> None:
        self.marcar(daqui_a(30))
        self.consentir("transacao", False)
        self.vencer()
        self.volta()
        self.assertEqual(self.lembretes()[0][:2], ("pendente", "SEM_OPT_IN"))

    def test_a_loja_que_desligou_entretanto_nao_envia(self) -> None:
        self.marcar(daqui_a(30))
        self.definir("lembretes.marcacao", False)
        self.vencer()
        self.volta()
        self.assertEqual(self.lembretes()[0][:2], ("pendente", "LOJA_DESLIGOU"))

    def test_transitoria_o_job_esteve_parado_e_o_lembrete_sai_ao_voltar_com_o_atraso(self) -> None:
        self.marcar(daqui_a(5))
        self.vencer(atraso_min=90)
        [linha] = self.volta()
        self.assertEqual(linha["outcome"], "lembrete_emitido")
        self.assertGreaterEqual(linha["latency_ms"], 90 * 60_000)

    def test_depois_da_hora_da_marcacao_nunca_sai(self) -> None:
        self.marcar(daqui_a(5))
        self.semente.execute(
            "UPDATE platform.reminders SET enviar_at = now() - interval '3 hours', proxima_at = now() - interval '3 hours', "
            " validade_ate = now() - interval '1 minute' WHERE tenant_id = %s", (self.tenant,))
        self.volta()
        self.assertEqual(self.lembretes()[0][:2], ("saltado", "FORA_DE_TEMPO"))
        self.assertEqual(self.respostas(), [])

    def test_uma_volta_desligada_nao_mexe_em_nada(self) -> None:
        self.marcar(daqui_a(5))
        self.vencer()
        [linha] = self.acabar(self.correr("src/lembretes/varrer.ts", {"KAMBA_LEMBRETES": ""}))
        self.assertEqual(linha["outcome"], "lembretes_desligados")
        self.assertEqual(self.lembretes()[0][0], "pendente")


class TestCancelarERemarcar(ComLembretes):
    def regra(self) -> None:
        for dia in range(7):
            self.semente.execute(
                "INSERT INTO servicos.availability_rules (tenant_id, resource_id, dia_semana, inicio, fim) "
                "VALUES (%s, %s, %s, '08:00', '18:00')", (self.tenant, self.recurso, dia))

    def as_dez(self, dias: int) -> datetime.datetime:
        dia = (datetime.datetime.now(LUANDA) + datetime.timedelta(days=dias)).date()
        return datetime.datetime.combine(dia, datetime.time(10, 0), LUANDA)

    def slot(self, inicio: datetime.datetime) -> dict:
        fim = inicio + datetime.timedelta(minutes=DURACAO_MIN)
        em_utc = lambda d: d.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
        return {"serviceId": self.servico, "resourceId": self.recurso, "inicioAt": em_utc(inicio), "fimAt": em_utc(fim)}

    def test_cancelar_tira_o_lembrete(self) -> None:
        booking = self.marcar(daqui_a(30))["marcacao"]["bookingId"]
        self.operar("cancelar", booking)
        self.vencer()
        self.assertEqual(self.volta(), [])
        self.assertEqual(self.lembretes()[0][0], "cancelado")
        self.assertEqual(self.respostas(), [])

    def test_remarcar_deixa_so_o_da_hora_nova(self) -> None:
        self.regra()
        velha = self.marcar(self.as_dez(3))["marcacao"]["bookingId"]
        nova = self.operar("remarcar", velha, self.slot(self.as_dez(5)))
        self.assertIs(nova["lembrete"], False, "a janela fecha antes e nao ha template")
        estados = {referencia: (estado, enviar) for estado, _, enviar, referencia in self.lembretes()}
        self.assertEqual(estados[velha][0], "cancelado")
        self.assertEqual(estados[nova["bookingId"]], ("pendente", self.as_dez(4)))

    def test_cancelar_depois_de_emitido_e_antes_de_entregue_faz_a_resposta_caducar(self) -> None:
        booking = self.marcar(daqui_a(5))["marcacao"]["bookingId"]
        self.vencer()
        self.volta()
        self.operar("cancelar", booking)
        self.semente.execute(
            "SELECT validade_ate <= now(), entregue_at IS NULL FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.semente.fetchone()), (True, True))

    def test_cancelar_nao_espera_por_uma_resposta_que_o_consumidor_segura(self) -> None:
        booking = self.marcar(daqui_a(5))["marcacao"]["bookingId"]
        self.vencer()
        self.volta()
        segura = self.ligar("admin")
        cursor = segura.cursor()
        cursor.execute("SELECT reply_id FROM platform.agent_replies WHERE tenant_id = %s FOR UPDATE", (self.tenant,))
        self.operar("cancelar", booking)
        segura.rollback()

    def test_uma_marcacao_cancelada_por_outra_via_nao_e_lembrada(self) -> None:
        """A rede: quem cancele sem passar pelo modulo ainda encontra o portao da volta."""
        booking = self.marcar(daqui_a(5))["marcacao"]["bookingId"]
        self.semente.execute("UPDATE servicos.bookings SET estado = 'cancelada' WHERE booking_id = %s", (booking,))
        self.vencer()
        self.volta()
        self.assertEqual(self.lembretes()[0][:2], ("saltado", "MARCACAO_NAO_CONFIRMADA"))

    def test_concorrente_o_cancelamento_a_meio_ganha_e_nao_ha_impasse(self) -> None:
        """Quem cancela tranca a marcacao e depois o lembrete; a volta faz pela mesma ordem."""
        booking = self.marcar(daqui_a(5))["marcacao"]["bookingId"]
        self.vencer()
        cancela = self.ligar("admin")
        cursor = cancela.cursor()
        cursor.execute("UPDATE servicos.bookings SET estado = 'cancelada' WHERE booking_id = %s", (booking,))
        job = self.correr("src/lembretes/varrer.ts", {})
        self.esperar_tranca("com:lembretes", job)
        cursor.execute(
            "UPDATE platform.reminders SET estado = 'cancelado', tratado_at = now() WHERE tenant_id = %s", (self.tenant,))
        cancela.commit()
        linhas = self.acabar(job)
        self.assertEqual([x["outcome"] for x in linhas if x.get("tenant_id") == self.tenant], ["lembrete_de_outra_volta"])
        self.assertEqual(self.respostas(), [])

    def test_concorrente_a_remarcacao_no_momento_do_envio_deixa_o_da_hora_nova(self) -> None:
        """A volta ja segura a marcacao quando o cliente remarca: o que ela escreveu caduca, sem impasse."""
        self.regra()
        velha = self.marcar(self.as_dez(3))["marcacao"]["bookingId"]
        self.vencer()
        segura = self.ligar("admin")
        segura.cursor().execute("SELECT 1 FROM platform.reminders WHERE tenant_id = %s FOR UPDATE", (self.tenant,))
        job = self.correr("src/lembretes/varrer.ts", {})
        self.esperar_tranca("com:lembretes", job)
        pedido = {"operacao": "remarcar", "tenantId": self.tenant, "contactId": self.contacto, "id": velha,
                  "slot": self.slot(self.as_dez(5))}
        remarca = self.correr("tests/marcacoes_runner.ts", {"KAMBA_ENSAIO": json.dumps(pedido)})
        self.esperar_tranca("com:marcacoes-ensaio", remarca)
        segura.rollback()
        self.assertIn("lembrete_emitido", [x["outcome"] for x in self.acabar(job)])
        nova = self.acabar(remarca)[-1]
        self.assertEqual(nova["tipo"], "ok", nova)
        estados = {referencia: (estado, enviar) for estado, _, enviar, referencia in self.lembretes()}
        self.assertEqual(estados[nova["valor"]["bookingId"]], ("pendente", self.as_dez(4)))
        self.semente.execute(
            "SELECT count(*), bool_and(validade_ate < now()) FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.semente.fetchone()), (1, True))

    def esperar_tranca(self, aplicacao: str, processo) -> None:
        limite = time.monotonic() + PRAZO
        while True:
            self.semente.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (aplicacao,))
            if self.semente.fetchone()[0]:
                return
            self.assertTrue(processo.vivo() and time.monotonic() < limite, f"{aplicacao} nao esperou{processo.diagnostico()}")
            time.sleep(0.05)

    def test_duas_voltas_ao_mesmo_tempo_escrevem_uma_resposta(self) -> None:
        self.marcar(daqui_a(5))
        self.vencer()
        resultados: list[list[dict]] = []
        corridas = [threading.Thread(target=lambda: resultados.append(self.volta())) for _ in range(2)]
        for c in corridas:
            c.start()
        for c in corridas:
            c.join(PRAZO)
        emitidos = [x for r in resultados for x in r if x["outcome"] == "lembrete_emitido"]
        self.assertEqual((len(resultados), len(emitidos), len(self.respostas())), (2, 1, 1))


class TestIsolamento(ComLembretes):
    def test_uma_volta_trata_as_duas_lojas_e_cada_resposta_fica_na_sua(self) -> None:
        self.marcar(daqui_a(5))
        self.vencer()
        primeira, contacto = self.tenant, self.contacto
        self.nova_loja()
        self.assertNotEqual(self.tenant, primeira)
        self.marcar(daqui_a(5))
        self.vencer()
        self.volta()
        self.semente.execute(
            "SELECT tenant_id::text, contact_id::text FROM platform.agent_replies WHERE tenant_id = ANY(%s)",
            ([primeira, self.tenant],))
        self.assertEqual({tuple(x) for x in self.semente.fetchall()},
                         {(primeira, contacto), (self.tenant, self.contacto)})
