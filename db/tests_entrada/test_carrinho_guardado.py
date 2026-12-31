"""O carrinho guardado e o lembrete dele, com os processos de producao (KAM-393).

Quem guarda e o `server.ts` do COM, e quem lembra e o `src/lembretes/varrer.ts` do *job*.
As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada, no nome do
ensaio. A oferta ao cliente que volta mede-se no AGR
(`services/agr/tests/test_carrinho_guardado.py`), e o reenvio pelo consumidor `outbound`
em `packages/core-ts/tests_bd/resposta.bd.test.ts`.

As horas empurram-se na base, e nao se espera por elas. O silencio da noite mede-se nas
funcoes puras (`services/com/tests/carrinhos.test.ts`): aqui o `tests/carrinhos_runner.ts`
corre uma volta do *job* sem ele, para o ensaio nao depender da hora a que corre.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import time
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import PRECO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

FLAGS = {
    "KAMBA_CARRINHO_GUARDADO": "ligada",
    "KAMBA_LEMBRETE_DO_CARRINHO": "ligada",
    "KAMBA_DEFINICOES_DA_LOJA": "ligada",
}
PRAZO = 60


class ComCarrinhos(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({**FLAGS, **segredos})

    def setUp(self) -> None:
        super().setUp()
        self.cursor.execute(
            "INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde) "
            "SELECT 'v-lembretes', 'transacao', 'Aviso de ensaio', decode(repeat('ab', 32), 'hex'), now() - interval '1 day' "
            " WHERE NOT EXISTS (SELECT 1 FROM platform.consent_texts WHERE purpose = 'transacao')")

    def nova_loja(self) -> None:
        super().nova_loja()
        self.cursor.execute("SET session_replication_role = replica")
        self.cursor.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.cursor.execute("RESET session_replication_role")
        self.canal = factories.canal(self.cursor, self.tenant, estado="ativo")
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, 'bot', now(), now() + interval '24 hours')", (self.tenant, self.contacto, self.canal))

    def consentir(self, finalidade: str = "transacao", aceite: bool = True) -> None:
        self.cursor.execute(
            "INSERT INTO platform.consent_event (tenant_id, contact_id, purpose, text_version, accepted, canal, evidence_hash) "
            "SELECT %s, %s, %s, (SELECT version FROM platform.consent_texts WHERE purpose = 'transacao' "
            "   ORDER BY vigente_desde DESC LIMIT 1), %s, 'whatsapp', decode(%s, 'hex')",
            (self.tenant, self.contacto, finalidade, aceite, uuid.uuid4().hex * 2))

    def definir(self, chave: str, valor: object) -> None:
        self.cursor.execute(
            "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
            "VALUES (%s, %s, 1, %s::jsonb, 'owner', 'dono-1')", (self.tenant, chave, json.dumps(valor)))

    # ---------------------------------------------------------------- o COM

    def guardar(self, draft: str = "d1", guardado: str | None = None, qty: int = 1, sku: str = SKU) -> str | None:
        return self.guardar_e_dizer(draft, guardado, qty, sku)["guardadoId"]

    def guardar_e_dizer(self, draft: str, guardado: str | None = None, qty: int = 1, sku: str = SKU) -> dict:
        codigo, resposta = self.chamar("save-cart", {
            "contact_id": self.contacto, "guardado_id": guardado, "draft_id": draft, "total_minor": str(PRECO * qty),
            "linhas": [{"sku": sku, "qty": qty, "preco_minor": str(PRECO)}],
        })
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]

    def ler(self) -> dict | None:
        codigo, resposta = self.chamar("saved-cart", {"contact_id": self.contacto})
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]["carrinho"]

    def largar(self, guardado: str | None = None) -> bool:
        codigo, resposta = self.chamar("drop-cart", {"contact_id": self.contacto, "guardado_id": guardado})
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]["largado"]

    # --------------------------------------------------------------- a base

    def carrinhos(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT saved_cart_id::text, estado FROM platform.saved_carts WHERE tenant_id = %s ORDER BY criado_at", (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def lembrete(self, guardado: str) -> tuple:
        self.cursor.execute(
            "SELECT estado, motivo FROM platform.reminders WHERE tenant_id = %s AND tipo = 'carrinho' AND referencia_id = %s",
            (self.tenant, guardado))
        return tuple(self.cursor.fetchone())

    def respostas(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT chave, texto, botoes FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def por_valer(self) -> list[bool]:
        """De cada resposta escrita, se o consumidor ainda a pode entregar."""
        self.cursor.execute(
            "SELECT entregue_at IS NULL AND validade_ate > now() FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,))
        return [x[0] for x in self.cursor.fetchall()]

    def passar(self, horas: float) -> None:
        """Passam `horas` desde a ultima mensagem do cliente, e o lembrete vence."""
        self.cursor.execute(
            "UPDATE platform.conversations SET last_inbound_at = last_inbound_at - make_interval(secs => %s), "
            " window_expires_at = window_expires_at - make_interval(secs => %s) WHERE tenant_id = %s",
            (horas * 3600, horas * 3600, self.tenant))
        self.cursor.execute(
            "UPDATE platform.reminders SET enviar_at = now(), proxima_at = now() WHERE tenant_id = %s AND estado = 'pendente'",
            (self.tenant,))

    # -------------------------------------------------------------- o *job*

    def correr(self, guiao: str = "tests/carrinhos_runner.ts", **extra: str):
        processo = node.lancar("services/com", guiao, {
            "KAMBA_COM_DB_URL": node.url_da_base("app"), "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
            "KAMBA_LEMBRETES": "ligada", "KAMBA_ENV": "dev", "KAMBA_ENSAIO": self.tenant, **FLAGS, **extra,
        }, "carrinhos")
        self.addCleanup(lambda: processo.vivo() and processo.parar())
        return processo

    def acabar(self, processo) -> None:
        limite = time.monotonic() + PRAZO
        while processo.vivo():
            self.assertLess(time.monotonic(), limite, processo.diagnostico())
            time.sleep(0.05)
        self.assertIn('"falhados":0', processo.texto().replace(" ", ""), processo.diagnostico())

    def volta(self, **extra: str) -> None:
        self.acabar(self.correr(**extra))


class TestGuardar(ComCarrinhos):
    def test_caminho_feliz_guarda_se_e_le_se_com_o_nome_de_agora(self) -> None:
        guardado = self.guardar(qty=2)
        self.oferta(nome="Arroz agulha 5 kg")
        lido = self.ler()
        self.assertEqual((lido["guardadoId"], lido["totalMinor"]), (guardado, str(PRECO * 2)))
        self.assertEqual(lido["linhas"], [
            {"sku": SKU, "nome": "Arroz agulha 5 kg", "precoTipo": "fixo", "qty": 2, "precoMinor": str(PRECO)}])
        prazo = datetime.datetime.fromisoformat(lido["expiraAt"]) - datetime.datetime.fromisoformat(lido["mexidoAt"])
        self.assertEqual(prazo, datetime.timedelta(days=7))

    def test_o_prazo_e_da_loja(self) -> None:
        self.definir("carrinho.guardar_dias", 2)
        self.guardar()
        lido = self.ler()
        prazo = datetime.datetime.fromisoformat(lido["expiraAt"]) - datetime.datetime.fromisoformat(lido["mexidoAt"])
        self.assertEqual(prazo, datetime.timedelta(days=2))

    def test_diz_que_substituiu_so_quando_havia_um_em_vigor(self) -> None:
        disse = lambda *a, **k: self.guardar_e_dizer(*a, **k)["substituiu"]  # noqa: E731
        self.assertFalse(disse("d1"), "o primeiro")
        self.assertFalse(disse("d1", qty=2), "a continuacao")
        self.assertTrue(disse("d2"))
        self.assertFalse(disse("d2"), "o turno repetido: quem o lembra e o AGR")
        self.cursor.execute("UPDATE platform.saved_carts SET expira_at = now() WHERE tenant_id = %s", (self.tenant,))
        self.assertFalse(disse("d3"), "o anterior tinha vencido")

    def test_um_artigo_apagado_conta_se_e_os_outros_ficam(self) -> None:
        self.guardar()
        self.assertEqual(self.ler()["apagadas"], 0)
        self.cursor.execute(
            "UPDATE platform.saved_carts SET linhas = linhas || '[{\"sku\": \"JA-NAO-HA\", \"qty\": 1, \"preco_minor\": null}]'::jsonb "
            " WHERE tenant_id = %s", (self.tenant,))
        lido = self.ler()
        self.assertEqual(([x["sku"] for x in lido["linhas"]], lido["apagadas"]), ([SKU], 1))
        self.oferta(deleted_at=datetime.datetime.now(datetime.UTC))
        lido = self.ler()
        self.assertEqual((lido["linhas"], lido["apagadas"]), ([], 2))

    def test_continuar_muda_a_linha_e_comecar_outro_fecha_a_anterior(self) -> None:
        primeiro = self.guardar("d1")
        self.assertEqual(self.guardar("d1", qty=2), primeiro)
        # O rascunho muda numa retoma; a continuacao diz-se pelo id.
        self.assertEqual(self.guardar("d2", guardado=primeiro), primeiro)
        segundo = self.guardar("d3")
        self.assertEqual(self.carrinhos(), [(primeiro, "substituido"), (segundo, "aberto")])
        self.assertEqual(self.lembrete(primeiro)[0], "cancelado")

    def test_passado_o_prazo_nao_se_oferece_e_o_seguinte_fecha_o(self) -> None:
        primeiro = self.guardar("d1")
        self.cursor.execute("UPDATE platform.saved_carts SET expira_at = now() WHERE tenant_id = %s", (self.tenant,))
        self.assertIsNone(self.ler())
        segundo = self.guardar("d1", guardado=primeiro)
        self.assertEqual(self.carrinhos(), [(primeiro, "expirado"), (segundo, "aberto")])

    def test_validacao_um_artigo_despublicado_le_se_para_se_poder_nomear(self) -> None:
        self.guardar()
        self.oferta(estado="rascunho")
        self.assertEqual([x["nome"] for x in self.ler()["linhas"]], ["Arroz 5 kg"])

    def test_largar_cala_o_lembrete_e_um_botao_antigo_nao_larga_o_novo(self) -> None:
        velho = self.guardar("d1")
        novo = self.guardar("d2")
        self.assertFalse(self.largar(velho))
        self.assertTrue(self.largar(novo))
        self.assertTrue(self.largar(novo), "o mesmo toque repetido")
        self.assertFalse(self.largar())
        self.assertIsNone(self.ler())
        self.assertEqual(self.lembrete(novo), ("cancelado", None))

    def test_o_carrinho_de_um_contacto_nao_e_de_outro_nem_de_outra_loja(self) -> None:
        guardado = self.guardar()
        self.contacto = factories.contacto(self.cursor, self.tenant)
        self.assertIsNone(self.ler())
        self.assertFalse(self.largar(guardado))
        tenant, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertIsNone(self.ler())
        self.assertFalse(self.largar(guardado))
        self.tenant = tenant
        self.assertEqual(self.carrinhos(), [(guardado, "aberto")])

    def test_concorrente_dois_a_guardar_ao_mesmo_tempo_deixam_um_aberto(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(6) as ex:
            codigos = list(ex.map(lambda n: self.chamar("save-cart", {
                "contact_id": self.contacto, "draft_id": f"d{n}", "total_minor": "1",
                "linhas": [{"sku": SKU, "qty": 1}]})[0], range(6)))
        self.assertIn(200, codigos)
        self.assertEqual([e for _, e in self.carrinhos()].count("aberto"), 1)

    def test_um_corpo_fora_da_forma_e_400(self) -> None:
        bom = {"contact_id": self.contacto, "draft_id": "d1", "total_minor": "1", "linhas": [{"sku": SKU, "qty": 1}]}
        for mau in ({"linhas": []}, {"linhas": [{"sku": SKU, "qty": 0}]}, {"linhas": [{"sku": SKU, "qty": 1}] * 2},
                    {"linhas": [{"sku": SKU, "qty": 1, "preco_minor": "-1"}]}, {"contact_id": "x"}, {"guardado_id": 3},
                    {"guardado_id": "x"}, {"total_minor": None}, {"draft_id": ""}):
            with self.subTest(mau=mau):
                self.assertEqual(self.chamar("save-cart", {**bom, **mau})[0], 400)
        self.assertEqual(self.carrinhos(), [])


class TestEncomenda(ComCarrinhos):
    def test_a_encomenda_fecha_o_carrinho_de_que_nasceu(self) -> None:
        self.consentir()
        corpo = self.confirmacao()
        guardado = self.guardar(corpo["draft_id"])
        self.passar(3)
        self.criar(corpo)
        self.cursor.execute(
            "SELECT c.estado, c.order_id = o.id FROM platform.saved_carts c JOIN platform.orders_mirror o USING (tenant_id) "
            " WHERE c.tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.cursor.fetchone()), ("encomendado", True))
        self.volta()
        self.assertEqual((self.lembrete(guardado)[0], self.respostas()), ("cancelado", []))
        # O turno que guarda depois da encomenda, atrasado, nao o reabre.
        self.assertIsNone(self.guardar(corpo["draft_id"]))
        self.assertIsNone(self.ler())

    def test_a_encomenda_de_outro_carrinho_nao_fecha_este_mas_cala_o_e_ja_nao_se_oferece(self) -> None:
        """O AGR nao conseguiu guardar o rascunho que o cliente confirmou: oferecer o de antes era vender duas vezes."""
        self.consentir()
        guardado = self.guardar("outro")
        self.assertIsNotNone(self.ler())
        self.criar(self.confirmacao())
        self.assertEqual(self.carrinhos(), [(guardado, "aberto")])
        self.assertIsNone(self.ler())
        self.passar(3)
        self.volta()
        self.assertEqual((self.lembrete(guardado), self.respostas()), (("saltado", "CARRINHO_FECHADO"), []))
        self.assertFalse(self.guardar_e_dizer("seguinte")["substituiu"], "ja o tinha comprado")
        self.assertIsNotNone(self.ler())

    def test_a_encomenda_depois_do_lembrete_escrito_e_por_entregar_caduca_o(self) -> None:
        self.consentir()
        corpo = self.confirmacao()
        guardado = self.guardar(corpo["draft_id"])
        self.passar(3)
        self.volta()
        self.assertEqual((self.lembrete(guardado)[0], self.por_valer()), ("emitido", [True]))
        self.criar(corpo)
        self.assertEqual(self.por_valer(), [False])

    def test_sem_carrinho_guardado_a_encomenda_cria_se_na_mesma(self) -> None:
        self.criar(self.confirmacao())
        self.assertEqual(self.contar("orders_mirror"), 1)


class TestLembrete(ComCarrinhos):
    def setUp(self) -> None:
        super().setUp()
        self.consentir()

    def test_na_janela_sai_um_com_os_dois_botoes_e_a_segunda_volta_nao_o_repete(self) -> None:
        guardado = self.guardar()
        self.passar(3)
        self.volta()
        self.volta()
        [(chave, texto, botoes)] = self.respostas()
        self.assertEqual(chave, f"{guardado}:reminder:carrinho")
        self.assertNotIn(SKU, texto)
        self.assertEqual(botoes, [
            {"id": f"cart:retomar:{guardado}", "titulo": "Ver o carrinho"},
            {"id": f"cart:largar:{guardado}", "titulo": "Esvaziar carrinho"}])
        self.cursor.execute(
            "SELECT validade_ate, now() FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,))
        validade, agora = self.cursor.fetchone()
        self.assertLessEqual(validade - agora, datetime.timedelta(hours=24))
        limite = agora.astimezone(datetime.UTC).replace(hour=19, minute=0, second=0, microsecond=0)
        limite += datetime.timedelta(days=int(limite <= agora))
        self.assertLessEqual(validade, limite, "nao se entrega depois das 20:00 de Luanda")
        self.assertTrue(self.ler()["lembrado"])
        # Mexer no carrinho depois do lembrete nao da direito a outro.
        self.guardar(qty=2)
        self.passar(3)
        self.volta()
        self.assertEqual((self.lembrete(guardado)[0], len(self.respostas())), ("emitido", 1))

    def test_o_processo_verdadeiro_tambem_trata_os_carrinhos(self) -> None:
        """O `varrer.ts` com as duas flags: de noite adia, de dia emite. Nunca fica por ler."""
        guardado = self.guardar()
        self.passar(3)
        processo = self.correr("src/lembretes/varrer.ts")
        self.assertTrue(esperar_por(lambda: not processo.vivo(), PRAZO), processo.diagnostico())
        self.assertIn(self.lembrete(guardado), (("emitido", None), ("pendente", "HORAS_DE_SILENCIO")))

    def test_permanente_janela_fechada_ou_sem_consentimento_nunca_sai(self) -> None:
        guardado = self.guardar()
        self.passar(25)
        self.volta()
        self.assertEqual(self.lembrete(guardado), ("pendente", "WINDOW_CLOSED"))
        self.cursor.execute(
            "UPDATE platform.reminders SET enviar_at = now() - interval '2 hours', proxima_at = now(), "
            "       validade_ate = now() - interval '1 minute' WHERE tenant_id = %s", (self.tenant,))
        self.volta()
        self.assertEqual(self.lembrete(guardado), ("saltado", "WINDOW_CLOSED"))
        self.nova_loja()
        guardado = self.guardar()
        self.passar(3)
        self.volta()
        self.assertEqual(self.lembrete(guardado), ("saltado", "SEM_OPT_IN"))
        self.assertEqual(self.respostas(), [])

    def test_quem_escreveu_parar_nao_e_lembrado_nem_depois_de_continuar(self) -> None:
        guardado = self.guardar()
        self.consentir("marketing", False)  # o «Continuar» devolve o modo `bot`, e nao isto
        self.passar(3)
        self.volta()
        self.assertEqual((self.lembrete(guardado), self.respostas()), (("saltado", "CONTACTO_PAROU"), []))

    def test_o_lembrete_so_e_a_ultima_coisa_ate_haver_outra_resposta(self) -> None:
        self.guardar()
        self.assertFalse(self.ler()["lembrado"])
        self.passar(3)
        self.volta()
        self.assertTrue(self.ler()["lembrado"])
        self.cursor.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto) "
            "SELECT tenant_id, 'outra', contact_id, id, 'whatsapp', 'Bom dia' FROM platform.conversations WHERE tenant_id = %s",
            (self.tenant,))
        self.assertFalse(self.ler()["lembrado"])

    def test_em_modo_humano_pausado_ou_depois_do_parar_nao_sai(self) -> None:
        for modo, parou, motivo in (("humano", False, "CONVERSA_COM_PESSOA"), ("pausada", False, "CONVERSA_PAUSADA"),
                                    ("pausada", True, "CONTACTO_PAROU")):
            with self.subTest(modo=modo, parou=parou):
                self.nova_loja()
                self.consentir()
                guardado = self.guardar()
                if parou:
                    self.consentir("marketing", False)
                self.cursor.execute("UPDATE platform.conversations SET mode = %s WHERE tenant_id = %s", (modo, self.tenant))
                self.passar(3)
                self.volta()
                estado = "saltado" if parou else "pendente"
                self.assertEqual((self.lembrete(guardado), self.respostas()), ((estado, motivo), []))

    def test_o_cliente_a_escrever_ou_a_loja_que_desligou_adiam(self) -> None:
        guardado = self.guardar()
        self.passar(1)
        self.volta()
        self.assertEqual(self.lembrete(guardado), ("pendente", "CLIENTE_ACTIVO"))
        self.definir("carrinho.lembrar", False)
        self.passar(3)
        self.volta()
        self.assertEqual((self.lembrete(guardado), self.respostas()), (("pendente", "LOJA_DESLIGOU"), []))

    def test_com_o_assistente_parado_por_falta_da_mensalidade_espera_e_sai_quando_volta(self) -> None:
        """KAM-534: um lembrete chamava o cliente para uma conversa em que ninguem lhe respondia."""
        guardado = self.guardar()
        self.passar(3)
        self.cursor.execute(
            "INSERT INTO platform.subscriptions (tenant_id, plano, assistente_parado_em) VALUES (%s, 'vendedor', now())", (self.tenant,))
        self.addCleanup(self.cursor.execute, "DELETE FROM platform.subscriptions WHERE tenant_id = %s", (self.tenant,))
        self.volta(KAMBA_MENSALIDADE="ligada", KAMBA_PARAGEM_DO_ASSISTENTE="ligada")
        self.assertEqual((self.lembrete(guardado), self.respostas()), (("pendente", "ASSISTENTE_PARADO"), []))
        self.cursor.execute("UPDATE platform.subscriptions SET assistente_parado_em = NULL WHERE tenant_id = %s", (self.tenant,))
        self.passar(1)
        self.volta(KAMBA_MENSALIDADE="ligada", KAMBA_PARAGEM_DO_ASSISTENTE="ligada")
        self.assertEqual((self.lembrete(guardado)[0], len(self.respostas())), ("emitido", 1))

    def test_um_carrinho_sem_nada_a_venda_nao_se_lembra(self) -> None:
        for campos in ({"estado": "rascunho"}, {"stock_quantidade": 0}):
            with self.subTest(campos=campos):
                self.nova_loja()
                self.consentir()
                guardado = self.guardar()
                self.oferta(**campos)
                self.passar(3)
                self.volta()
                self.assertEqual((self.lembrete(guardado), self.respostas()), (("saltado", "SEM_ARTIGOS_A_VENDA"), []))

    def test_parcial_o_job_que_morre_a_meio_nao_deixa_enviado_por_marcar(self) -> None:
        """A resposta e a marca sao a mesma transaccao: morto antes dela, nada ficou; a volta seguinte envia."""
        guardado = self.guardar()
        self.passar(3)
        segura = ligacao.ligar("admin")
        self.addCleanup(segura.close)
        segura.cursor().execute("SELECT 1 FROM platform.reminders WHERE tenant_id = %s FOR UPDATE", (self.tenant,))
        processo = self.correr()
        self.assertTrue(esperar_por(lambda: self.a_espera("com:carrinhos-ensaio"), PRAZO), processo.diagnostico())
        processo.parar()
        segura.rollback()
        self.assertEqual((self.lembrete(guardado)[0], self.respostas()), ("pendente", []))
        self.volta()
        self.assertEqual((self.lembrete(guardado)[0], len(self.respostas())), ("emitido", 1))

    def test_timeout_e_duas_voltas_ao_mesmo_tempo_um_so_lembrete(self) -> None:
        guardado = self.guardar()
        self.passar(3)
        for processo in [self.correr() for _ in range(3)]:
            self.acabar(processo)
        self.assertEqual((self.lembrete(guardado)[0], len(self.respostas())), ("emitido", 1))

    def test_concorrente_a_encomenda_que_nasce_enquanto_o_job_escolhe_ganha(self) -> None:
        guardado = self.guardar()
        self.passar(3)
        encomenda = ligacao.ligar("admin")
        self.addCleanup(encomenda.close)
        c = encomenda.cursor()
        c.execute("SELECT 1 FROM platform.saved_carts WHERE tenant_id = %s FOR UPDATE", (self.tenant,))
        processo = self.correr()
        self.assertTrue(esperar_por(lambda: self.a_espera("com:carrinhos-ensaio"), PRAZO), processo.diagnostico())
        # O fecho, na forma do que a encomenda faz; `largado` dispensa semear uma encomenda.
        c.execute("UPDATE platform.saved_carts SET estado = 'largado', fechado_at = now() WHERE tenant_id = %s", (self.tenant,))
        encomenda.commit()
        self.acabar(processo)
        self.assertEqual((self.lembrete(guardado), self.respostas()), (("saltado", "CARRINHO_FECHADO"), []))

    def a_espera(self, aplicacao: str) -> bool:
        self.cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (aplicacao,))
        return self.cursor.fetchone()[0] > 0


class TestDesligada(ComCarrinhos):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return EncomendasDoCom.lancar_com.__func__(cls, segredos)

    def test_com_a_flag_por_ligar_as_rotas_dao_501_e_a_encomenda_nao_muda(self) -> None:
        for rota in ("save-cart", "saved-cart", "drop-cart"):
            self.assertEqual(self.chamar(rota, {"contact_id": self.contacto})[0], 501, rota)
        self.criar(self.confirmacao())
        self.assertEqual(self.carrinhos(), [])
