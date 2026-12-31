"""Os vinte estados da venda, um por um: a conversa ate la, o que se guarda e o que se le (KAM-445).

**De S01 a S14, S19 e S20** a conversa corre no grafo inteiro do Vendedor, com os duplos dos ensaios do AGR, e cada turno
guarda-se como em producao: a `GuardaDoEstadoDaVenda`, a ligacao `kamba_app`, a RLS e a `platform.estado_da_venda`. **De S15 a S18** ja nao ha
turnos do cliente: quem anda e a loja, e a encomenda avanca pelas tabelas da preparacao e da entrega.

**Duas costuras, de proposito.** O COM do grafo e um duplo, e a encomenda que ele cria nao existe na base: o passo leva a
referencia de uma que existe. E a encomenda passa a paga e a entregue com os gatilhos dela parados (`em_estado`): esse
caminho mede-se em `tests_pagamentos` e em `tests_entrada/test_entrega.py`.

O nome do ficheiro conta, pela razao do `test_passo_da_venda`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import sys
from types import SimpleNamespace

import ligacao as ligacao_mod
from tests import base
from tests_agr import test_passo_da_venda as passo_da_venda

from kamba_agr.tls import estado_da_venda as guarda
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.verticais.vendedor import estado_da_venda as ev
from kamba_agr.verticais.vendedor.menu import so_saudou

# Os duplos do Vendedor vivem ao lado dos ensaios dele. No fim do caminho: nenhum nome daqui muda de dono.
sys.path.append(str(base.DB.parent / "services/agr/tests"))

import test_consulta_da_encomenda as consulta  # noqa: E402
import test_dados_do_cliente as dados  # noqa: E402
import test_revisao_da_encomenda as revisao  # noqa: E402
from test_carrinho_de_varias_linhas import CAMISA  # noqa: E402
from test_ponto_de_levantamento import TALATONA  # noqa: E402

#: A tabela do KAM-416, completa.
VINTE = {
    "S01": "atendimento_inicial",
    "S02": "identificacao_da_intencao",
    "S03": "pesquisa_de_produtos",
    "S04": "apresentacao_de_resultados",
    "S05": "seleccao_de_produto",
    "S06": "configuracao_de_produto",
    "S07": "carrinho",
    "S08": "identificacao_do_cliente",
    "S09": "escolha_da_entrega",
    "S10": "revisao_da_encomenda",
    "S11": "confirmacao_da_encomenda",
    "S12": "seleccao_do_pagamento",
    "S13": "pagamento_pendente",
    "S14": "pagamento_em_verificacao",
    "S15": "pagamento_confirmado",
    "S16": "preparacao_da_encomenda",
    "S17": "expedicao_ou_levantamento",
    "S18": "venda_concluida",
    "S19": "atendimento_humano",
    "S20": "cancelamento",
}
PREPARAR = (
    "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
    "VALUES (%s, %s, now(), 'loja', 'dono', 'dono-1')"
)
PRONTA = "UPDATE platform.order_preparations SET estado = 'pronta', version = version + 1 WHERE order_id = %s"
SAIR = (
    "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, prazo_at, actor_kind, actor_id) "
    "VALUES (%s, %s, 'em_transito', now() + interval '1 hour', 'dono', 'dono-1')"
)
LEVANTAR = (
    "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, recebido_por, actor_kind, actor_id) "
    "VALUES (%s, %s, 'entregue', 'cliente', 'dono', 'dono-1')"
)
FALHAR = (
    "UPDATE platform.order_deliveries SET estado = 'falhada', motivo_falha = 'cliente_ausente', version = version + 1 "
    "WHERE order_id = %s"
)
VOLTAR_A_SAIR = (
    "UPDATE platform.order_deliveries SET estado = 'em_transito', motivo_falha = NULL, version = version + 1, "
    "prazo_at = now() + interval '1 hour' WHERE order_id = %s"
)
ENTREGAR = (
    "UPDATE platform.order_deliveries SET estado = 'entregue', recebido_por = 'cliente', version = version + 1 "
    "WHERE order_id = %s"
)


class _DaBase(passo_da_venda._ComPedidoAEspera):
    """A conversa e a encomenda do KAM-416, com os passos da loja por cima."""

    _conversa = passo_da_venda.TestEstadoDaVenda._conversa
    em_estado = passo_da_venda.TestEstadoDaVenda.em_estado
    ler = passo_da_venda.TestEstadoDaVenda.ler

    def setUp(self) -> None:
        super().setUp()
        self.conversa = self._conversa(self.tenant, self.comprador)
        for tabela in ("order_preparations", "order_preparation_log", "order_deliveries", "order_delivery_log"):
            self.addCleanup(self._apagar_as_linhas, tabela)

    def _apagar_as_linhas(self, tabela: str) -> None:
        """Ninguem apaga estas linhas em producao: so com os gatilhos parados, para a loja do ensaio se poder apagar."""
        self._sem_gatilhos(tabela, f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    @staticmethod
    def _sem_gatilhos(tabela: str, sql: str, valores: tuple) -> None:
        admin = ligacao_mod.ligar("admin")
        try:
            c = admin.cursor()
            c.execute("SET LOCAL session_replication_role = 'replica'")
            c.execute(sql, valores)
            admin.commit()
        finally:
            admin.close()

    def meio(self, meio: str, modo: str) -> None:
        self._sem_gatilhos(
            "orders_mirror", "UPDATE platform.orders_mirror SET meio_pagamento = %s, entrega_modo = %s WHERE id = %s",
            (meio, modo, self.encomenda))

    def loja(self, sql: str) -> str | None:
        """Um passo da loja, com os gatilhos da preparacao e da entrega a valer. Devolve o que se le depois."""
        valores = (self.tenant, self.encomenda) if sql.startswith("INSERT") else (self.encomenda,)
        self.semente.execute(sql, valores)
        return self.ler()

    def acabar(self, fim, relogio) -> str | None:
        """O fim de um turno, pela porta que o `turno.py` chama. Devolve o que a funcao le depois."""
        avisos: list[str] = []

        def passo(estado, agora):
            p = ev.passo_do_turno(estado, agora)
            return dataclasses.replace(p, encomenda=self.encomenda) if p is not None and p.encomenda else p

        porta = guarda.GuardaDoEstadoDaVenda(
            lambda: ligacao_mod.ligar("app"), passo, avisos.append, relogio,
            voltou=so_saudou, retomou=lambda _tenant, estado: self.retomas.append(estado))
        quem = SimpleNamespace(tenant_id=self.tenant, conversation_id=self.conversa)
        asyncio.run(porta.ao_acabar(quem, fim))
        self.assertEqual(avisos, [])
        return self.ler()


class TestVinteEstados(_DaBase):
    def setUp(self) -> None:
        super().setUp()
        self.retomas: list[str] = []
        self.vistos: list[str] = []

    def conversar(self, molde):
        """Uma conversa no grafo inteiro, com os duplos de um ensaio do AGR."""
        caso = type(molde.__name__, (molde,), {"runTest": lambda _: None})()
        caso.setUp()
        self.addCleanup(caso.doCleanups)
        return caso

    def turno(self, caso, estado: str, fim) -> None:
        conversa = getattr(caso, "conversa", caso)
        lido = self.acabar(fim, conversa.relogio)
        self.assertEqual(lido, VINTE[estado], estado)
        self.vistos.append(estado)

    def da_loja(self, estado: str, lido: str | None) -> None:
        self.assertEqual(lido, VINTE[estado], estado)
        self.vistos.append(estado)

    def test_uma_compra_de_ponta_a_ponta_passa_pelos_vinte(self) -> None:
        # Quem chega sem dizer o que quer.
        c = self.conversar(revisao.ComRevisao)
        self.turno(c, "S02", c.diz("xpto asdf"))
        self.turno(c, "S01", c.diz("olá, bom dia"))
        self.turno(c, "S03", c.diz("têm bicicletas?"))
        self.turno(c, "S04", c.diz("quanto custa a camisa azul?"))
        self.turno(c, "S05", c.toca(f"opt:{CAMISA}"))
        self.turno(c, "S06", c.diz("quero comprar 2 ou 3 camisa azul"))
        # Desiste, e a conversa seguinte recomeca de onde esta ficou.
        c.compra()
        self.turno(c, "S20", c.diz("cancelar"))

        d = self.conversar(dados.ComDados)
        d.diz("quero comprar uma camisa azul")
        self.turno(d, "S08", d.toca(d.opcao("Confirmar")))

        c = self.conversar(revisao.ComRevisao)
        c.com.meios = ["transferencia", "numerario_loja"]
        self.turno(c, "S09", c.diz("quero comprar uma camisa azul"))
        self.turno(c, "S10", c.toca(f"ponto:{TALATONA['id']}"))
        self.turno(c, "S07", c.toca(c.opcao("Alterar")))
        c.compra()
        self.turno(c, "S12", c.toca(c.opcao("Confirmar")))
        # A encomenda acaba de nascer e a cobranca ainda nao: e o que o COM deixa nesse turno.
        um, outro = (i for i in (*c.botoes, *c.lista) if i.startswith("meio:"))
        self.em_estado("criada")
        self.turno(c, "S11", c.toca(um))
        self.em_estado("aguarda_pagamento")
        self.turno(c, "S13", c.toca(outro))

        self.semente.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (self.encomenda,))
        [numero] = self.semente.fetchone()
        p = self.cliente_da_consulta(numero)
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.declaracao", None, self.agora)
        self.turno(p, "S14", p.diz("já paguei"))

        # Daqui em diante anda a loja.
        self.em_estado("paga")
        self.da_loja("S15", self.ler())
        self.da_loja("S16", self.loja(PREPARAR))
        self.da_loja("S17", self.loja(PRONTA))
        self.loja(LEVANTAR)
        self.em_estado("entregue")
        self.da_loja("S18", self.ler())

        self.semente.execute("UPDATE platform.conversations SET mode = 'humano' WHERE id = %s", (self.conversa,))
        self.da_loja("S19", self.ler())
        self.assertEqual(sorted(self.vistos), sorted(VINTE), "um estado sem ensaio, ou visto duas vezes")
        self.assertEqual(self.retomas, ["identificacao_da_intencao"], "so a saudacao diz onde se estava antes dela")

    def cliente_da_consulta(self, numero: str):
        return consulta.Conversa(consulta.aberta(numero), tools=consulta.Tools(lambda _argumentos: "declarado"))

    def test_quem_volta_com_a_encomenda_a_andar_diz_onde_ela_vai_e_nao_a_apaga(self) -> None:
        guarda.guardar(self.app, self.tenant, self.conversa,
                       guarda.PassoDaVenda(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda))
        self.em_estado("paga")
        self.loja(PREPARAR)
        c = self.conversar(revisao.ComRevisao)
        for _ in range(2):
            self.assertEqual(self.acabar(c.diz("bom dia"), c.conversa.relogio), VINTE["S16"])
        self.assertEqual(self.retomas, [VINTE["S16"]] * 2)

    def test_nenhum_valor_sem_estado_nem_estado_sem_valor(self) -> None:
        """O que a funcao pode responder e o que a coluna aceita sao os vinte, e mais nenhum."""
        self.assertEqual(list(VINTE), [f"S{n:02d}" for n in range(1, 21)])
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE oid = 'platform.estado_da_venda(uuid)'::regprocedure")
        da_funcao = set(re.findall(r"(?:THEN|ELSE) '(\w+)'", self.semente.fetchone()[0]))
        self.semente.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'conversations_estado_da_venda_ck'")
        da_coluna = set(re.findall(r"'(\w+)'", self.semente.fetchone()[0]))
        self.assertEqual(da_funcao | da_coluna, set(VINTE.values()))
        self.assertEqual(len(set(VINTE.values())), 20)
        # Os que so a leitura diz: nenhum turno os guarda.
        self.assertEqual(
            da_funcao - da_coluna, {VINTE[s] for s in ("S15", "S16", "S17", "S18", "S19")})


class TestDepoisDoPagamento(_DaBase):
    """A preparacao e a entrega, por cada maneira de pagar e de receber."""

    def setUp(self) -> None:
        super().setUp()
        guarda.guardar(self.app, self.tenant, self.conversa,
                       guarda.PassoDaVenda(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda))

    def test_ao_domicilio_paga_so_sai_da_preparacao_quando_sai_da_loja(self) -> None:
        self.meio("transferencia", "entrega")
        self.em_estado("paga")
        self.assertEqual(self.loja(PREPARAR), VINTE["S16"])
        self.assertEqual(self.loja(PRONTA), VINTE["S16"], "pronta para entregar ainda nao saiu")
        self.assertEqual(self.loja(SAIR), VINTE["S17"])
        self.assertEqual(self.loja(FALHAR), VINTE["S17"])
        self.assertEqual(self.loja(VOLTAR_A_SAIR), VINTE["S17"])
        # A linha da encomenda pode ficar em `paga`, se o segundo passo falhar (0134).
        self.assertEqual(self.loja(ENTREGAR), VINTE["S18"])

    def test_em_numerario_le_se_onde_a_encomenda_esta_e_no_fim_o_que_falta_pagar(self) -> None:
        self.meio("numerario_entrega", "entrega")
        self.assertEqual(self.ler(), VINTE["S13"])
        self.assertEqual(self.loja(PREPARAR), VINTE["S16"])
        self.loja(PRONTA)
        self.assertEqual(self.loja(SAIR), VINTE["S17"])
        self.assertEqual(self.loja(ENTREGAR), VINTE["S13"], "entregue por pagar: falta o dinheiro")

    def test_uma_declaracao_por_confirmar_vale_mais_do_que_a_preparacao(self) -> None:
        self.meio("numerario_loja", "levantamento")
        self.loja(PREPARAR)
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.declaracao", None, self.agora)
        self.assertEqual(self.ler(), VINTE["S14"])

    def test_quem_mudou_para_transferencia_depois_de_se_preparar_volta_a_ter_de_pagar(self) -> None:
        self.meio("numerario_loja", "levantamento")
        self.assertEqual(self.loja(PREPARAR), VINTE["S16"])
        self.meio("transferencia", "levantamento")
        self.assertEqual(self.ler(), VINTE["S13"])

    def test_cancelada_ou_devolvida_depois_de_preparada_e_um_cancelamento(self) -> None:
        self.em_estado("paga")
        self.loja(PREPARAR)
        for estado in ("cancelada", "expirada", "reembolso_pendente", "reembolsada"):
            with self.subTest(estado):
                self.em_estado(estado)
                self.assertEqual(self.ler(), VINTE["S20"])

    def test_outra_loja_nao_ve_a_preparacao(self) -> None:
        self.em_estado("paga")
        self.loja(PREPARAR)
        self.assertIsNone(guarda.ler(self.app, "00000000-0000-4000-8000-000000000000", self.conversa))
