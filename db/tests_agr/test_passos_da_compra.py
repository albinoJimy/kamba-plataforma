"""A sequencia dos passos de cada compra, e em que passo elas param (KAM-663).

Escreve-se pelo caminho do AGR (`tls/estado_da_venda.py`), como `kamba_app`, e le-se pela `platform.abandono_por_passo`.
Que detalhe cada turno deixa mede-se em `services/agr/tests/test_estado_da_venda.py`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import threading
import time
import uuid
from types import SimpleNamespace
from typing import Any

import ligacao as ligacao_mod
from tests import base, factories
from tests.base import ComBase, alembic_ok
from tests_agr import base as _caminhos  # noqa: F401 — poe o AGR no caminho

from kamba_agr.saida import INICIO_DO_TURNO
from kamba_agr.tls import estado_da_venda as guarda
from kamba_agr.tls.estado_da_venda import PassoDaVenda
from kamba_agr.verticais.vendedor import estado_da_venda as ev
from kamba_core import tenant_guard

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_passos_da_compra.py"))
HA_TRES_DIAS = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)


class TestPassosDaCompra(ComBase):
    def setUp(self) -> None:
        super().setUp()
        # Ligacoes proprias: as do `ligar` fecham antes das limpezas.
        admin, self.app = ligacao_mod.ligar("admin"), ligacao_mod.ligar("app")
        self.addCleanup(self.app.close)
        self.addCleanup(admin.close)
        self.semente = admin.cursor()
        self.tenant = self._loja()
        self.conversa = self._conversa()

    def _loja(self) -> str:
        loja = factories.tenant(self.semente)
        for tabela in ("tenants", "contacts", "tenant_channels", "conversations", "handoffs", "orders_mirror", "agent_replies"):
            coluna = "id" if tabela == "tenants" else "tenant_id"
            self.addCleanup(self._limpar, f"DELETE FROM platform.{tabela} WHERE {coluna} = %s", loja)
        return loja

    def _limpar(self, sql: str, loja: str) -> None:
        self.semente.execute(sql, (loja,))
        self.semente.connection.commit()

    def _conversa(self, tenant: str | None = None) -> str:
        tenant = tenant or self.tenant
        contacto, canal, conversa = factories.contacto(self.semente, tenant), factories.canal(self.semente, tenant), str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id) VALUES (%s, %s, %s, %s)",
            (conversa, tenant, contacto, canal),
        )
        self.semente.connection.commit()
        return conversa

    def responder(self, conversa: str, em: dt.datetime, tenant: str | None = None) -> None:
        self.semente.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, turno_iniciado_em) "
            "SELECT tenant_id, %s, contact_id, id, 'whatsapp', 'x', %s FROM platform.conversations WHERE id = %s",
            (str(uuid.uuid4()), em, conversa),
        )
        self.semente.connection.commit()

    def passar(self, *passos: str, conversa: str | None = None, desde: dt.datetime = HA_TRES_DIAS) -> str:
        """Um turno por passo, com um minuto entre eles."""
        conversa = conversa or self._conversa()
        for i, passo in enumerate(passos):
            em = desde + dt.timedelta(minutes=i)
            self.responder(conversa, em)
            guarda.guardar_na_resposta(self.app, self.tenant, conversa, PassoDaVenda(ev.CARRINHO, detalhe=passo), em)
        return conversa

    def guardados(self, conversa: str) -> list[str | None]:
        self.semente.execute(
            "SELECT passo_da_venda FROM platform.agent_replies WHERE conversation_id = %s ORDER BY turno_iniciado_em", (conversa,)
        )
        return [linha[0] for linha in self.semente.fetchall()]

    def abandono(self, tenant: str | None = None, ate: dt.datetime | None = None) -> dict[str, tuple[int, ...]]:
        with tenant_guard.tx(self.app, tenant or self.tenant) as c:
            c.execute(
                "SELECT * FROM platform.abandono_por_passo(%s, %s)",
                (HA_TRES_DIAS - dt.timedelta(days=30), ate or dt.datetime.now(dt.UTC)),
            )
            return {linha[0]: tuple(linha[1:]) for linha in c.fetchall()}

    def acabar_o_turno(self, passo: PassoDaVenda | None, inicio: dt.datetime, **opcoes: Any) -> list[str]:
        """Como o `turno.py`: o inicio vem do `ContextVar`. Devolve os avisos, e deixa na `demorou` o que o turno esperou."""
        avisos: list[str] = []
        porta = guarda.GuardaDoEstadoDaVenda(
            lambda: ligacao_mod.ligar("app"), lambda fim, _agora: fim, avisos.append, **opcoes
        )

        async def turno() -> None:
            antes = time.monotonic()
            await porta.ao_acabar(SimpleNamespace(tenant_id=self.tenant, conversation_id=self.conversa), passo)
            self.demorou = time.monotonic() - antes
            await porta.acabar_de_gravar()

        marca = INICIO_DO_TURNO.set(inicio)
        try:
            asyncio.run(turno())
        finally:
            INICIO_DO_TURNO.reset(marca)
        return avisos

    def prender(self) -> Any:
        """A linha da resposta trancada, como o `worker-canal` a tem enquanto fala com a Meta."""
        presa = ligacao_mod.ligar("admin")
        self.addCleanup(presa.close)
        presa.cursor().execute("SELECT 1 FROM platform.agent_replies WHERE conversation_id = %s FOR UPDATE", (self.conversa,))
        return presa

    # ---- o que se escreve

    def test_cada_turno_deixa_o_passo_dele_e_o_seguinte_nao_o_apaga(self) -> None:
        passos = (PassoDaVenda(ev.CARRINHO), PassoDaVenda(ev.ESCOLHA_DA_ENTREGA, detalhe="bairro"), None)
        for i, passo in enumerate(passos):
            inicio = HA_TRES_DIAS + dt.timedelta(minutes=i)
            self.responder(self.conversa, inicio)
            self.assertEqual(self.acabar_o_turno(passo, inicio), [])
        self.assertEqual(self.guardados(self.conversa), ["carrinho", "bairro", None])
        self.assertEqual(guarda.ler(self.app, self.tenant, self.conversa), "escolha_da_entrega")

    def test_o_que_a_conversa_recusa_a_resposta_nao_diz(self) -> None:
        ola = PassoDaVenda(ev.ATENDIMENTO_INICIAL, so_a_partir_de=ev._ANTES_DE_ESCOLHER)
        for i, passo in enumerate((PassoDaVenda(ev.CARRINHO), ola)):
            inicio = HA_TRES_DIAS + dt.timedelta(minutes=i)
            self.responder(self.conversa, inicio)
            self.assertEqual(self.acabar_o_turno(passo, inicio), [])
        self.assertEqual(self.guardados(self.conversa), ["carrinho", None])

    def test_duas_respostas_do_mesmo_turno_levam_o_mesmo_passo(self) -> None:
        self.responder(self.conversa, HA_TRES_DIAS)
        self.responder(self.conversa, HA_TRES_DIAS)
        self.assertEqual(self.acabar_o_turno(PassoDaVenda(ev.CARRINHO), HA_TRES_DIAS), [])
        self.assertEqual(self.guardados(self.conversa), ["carrinho", "carrinho"])
        self.assertEqual(self.abandono(), {"carrinho": (1, 1, 0, 0)})

    def test_um_envio_demorado_nao_perde_o_passo_nem_atrasa_o_turno(self) -> None:
        """G1 do lote 102, 2027-01-02: quatro dos seis passos de uma compra perderam-se, sem ninguem saber."""
        self.responder(self.conversa, HA_TRES_DIAS)
        presa = self.prender()
        solta = threading.Timer(1.5, presa.rollback)  # mais do que os 900 ms que a base da a cada escrita
        solta.start()
        self.addCleanup(solta.join)
        self.assertEqual(self.acabar_o_turno(PassoDaVenda(ev.CARRINHO), HA_TRES_DIAS), [])
        self.assertLess(self.demorou, 1.0, "o turno nao espera pelo envio")
        self.assertEqual(self.guardados(self.conversa), ["carrinho"])

    def test_o_passo_que_se_perde_diz_se_e_o_da_conversa_fica(self) -> None:
        self.responder(self.conversa, HA_TRES_DIAS)
        presa = self.prender()
        self.assertEqual(self.acabar_o_turno(PassoDaVenda(ev.CARRINHO), HA_TRES_DIAS, esperas=(0.1,)), ["passo_por_gravar"])
        presa.rollback()
        self.assertEqual(guarda.ler(self.app, self.tenant, self.conversa), "carrinho")
        self.assertEqual(self.guardados(self.conversa), [None])

    def test_um_turno_sem_resposta_a_que_ligar_o_passo_diz_se(self) -> None:
        self.responder(self.conversa, HA_TRES_DIAS)
        depois = HA_TRES_DIAS + dt.timedelta(seconds=1)
        self.assertEqual(self.acabar_o_turno(PassoDaVenda(ev.CARRINHO), depois), ["passo_sem_resposta"])

    def test_todos_os_passos_cabem_na_lista_e_outro_texto_nao(self) -> None:
        import re

        from kamba_agr.verticais.vendedor import ponto_da_compra as pc

        nossos = {v for n, v in vars(ev).items() if n.isupper() and isinstance(v, str) and not n.startswith("PREFIXO") and v.islower()}
        nossos -= {ev.VENDA_CONCLUIDA}
        nossos |= {*pc._DA_ENTREGA.values(), *pc._DOS_DADOS.values(), pc.OUTROS_DADOS, pc.PONTO_DE_LEVANTAMENTO}
        self.semente.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'agent_replies_passo_da_venda_ck'")
        self.assertEqual(set(re.findall(r"'([a-z_]+)'", self.semente.fetchone()[0])), nossos)

    # ---- o que se le

    def test_diz_onde_pararam_e_quem_acabou_nao_parou(self) -> None:
        self.passar("atendimento_inicial", "carrinho", "zona", "nome", "revisao_da_encomenda", "confirmacao_da_encomenda", "pagamento_pendente")
        self.passar("carrinho", "zona")
        self.passar("carrinho", "zona", "zona", "carrinho", "zona")
        self.assertEqual(
            self.abandono(),
            {
                "atendimento_inicial": (1, 0, 0, 0),
                "carrinho": (3, 0, 0, 0),
                "zona": (3, 2, 0, 0),
                "nome": (1, 0, 0, 0),
                "revisao_da_encomenda": (1, 0, 0, 0),
                "confirmacao_da_encomenda": (1, 0, 0, 0),
            },
        )
        self.assertEqual(list(self.abandono())[:3], ["atendimento_inicial", "carrinho", "zona"])

    def test_cancelar_e_passar_a_um_colega_contam_no_passo_em_que_foi(self) -> None:
        self.passar("carrinho", "morada", "cancelamento")
        com_colega = self.passar("carrinho", "morada")
        self.semente.execute(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo, opened_at) "
            "VALUES (%s, %s, %s, 'waiting', %s, %s)",
            (str(uuid.uuid4()), self.tenant, com_colega, "pedido_explicito", HA_TRES_DIAS + dt.timedelta(minutes=2)),
        )
        self.semente.connection.commit()
        self.assertEqual(self.abandono()["morada"], (2, 2, 1, 1))

    def test_24_horas_sem_passo_ou_uma_encomenda_separam_as_tentativas(self) -> None:
        conversa = self.passar("carrinho", "zona", desde=HA_TRES_DIAS - dt.timedelta(days=2))
        self.passar("carrinho", "confirmacao_da_encomenda", "seleccao_de_produto", conversa=conversa)
        visto = self.abandono()
        self.assertEqual(visto["carrinho"], (2, 0, 0, 0))
        self.assertEqual(visto["zona"], (1, 1, 0, 0))
        self.assertEqual(visto["seleccao_de_produto"], (1, 1, 0, 0))

    def test_quem_ainda_pode_voltar_ou_so_tratou_de_uma_encomenda_nao_conta(self) -> None:
        self.passar("carrinho", "zona", desde=dt.datetime.now(dt.UTC) - dt.timedelta(hours=2))
        self.passar("atendimento_inicial", "pagamento_pendente")
        self.passar("atendimento_inicial", "cancelamento")
        self.passar("pagamento_em_verificacao")
        self.assertEqual(self.abandono(), {})

    def test_largar_um_carrinho_e_pagar_outro_pedido_e_largar_o_carrinho(self) -> None:
        self.passar("carrinho", "zona", "pagamento_pendente")
        self.assertEqual(self.abandono(), {"carrinho": (1, 0, 0, 0), "zona": (1, 1, 0, 0)})

    def test_uma_encomenda_que_so_se_esclareceu_depois_nao_e_desistencia(self) -> None:
        conversa = self.passar("carrinho", "revisao_da_encomenda")
        self.semente.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, criado_at) "
            "SELECT tenant_id, contact_id, %s, 1000, '[]'::jsonb, %s FROM platform.conversations WHERE id = %s",
            (f"intent-{uuid.uuid4().hex[:12]}", HA_TRES_DIAS + dt.timedelta(minutes=3), conversa),
        )
        self.semente.connection.commit()
        self.assertEqual(self.abandono(), {"carrinho": (1, 0, 0, 0), "revisao_da_encomenda": (1, 0, 0, 0)})

    def test_o_periodo_conta_pelo_inicio_e_a_conversa_de_ensaio_fica_de_fora(self) -> None:
        ensaio = self.passar("carrinho")
        self.assertEqual(self.abandono(ate=HA_TRES_DIAS), {})
        self.semente.execute("UPDATE platform.conversations SET is_test = true WHERE id = %s", (ensaio,))
        self.semente.connection.commit()
        self.assertEqual(self.abandono(), {})

    def test_outra_loja_nao_ve_nem_escreve(self) -> None:
        conversa = self.passar("carrinho")
        outra = self._loja()
        self.assertEqual(self.abandono(tenant=outra), {})
        guarda.guardar_na_resposta(self.app, outra, conversa, PassoDaVenda(ev.CANCELAMENTO), HA_TRES_DIAS)
        self.assertEqual(self.guardados(conversa), ["carrinho"])


class TestDowngrade(ComBase):
    def test_desce_e_volta(self) -> None:
        [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
        alembic_ok("downgrade", linha.split('"')[1])
        try:
            c = self.ligar("admin").cursor()
            c.execute("SELECT to_regprocedure('platform.abandono_por_passo(timestamptz, timestamptz)')::text")
            self.assertIsNone(c.fetchone()[0])
        finally:
            alembic_ok("upgrade", "head")
