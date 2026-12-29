"""O comprovativo do cliente, contra o PostgreSQL (KAM-402).

As cadeias do `kamba_agr.verticais.vendedor.comprovativo_do_cliente` correm como `kamba_app`, com a RLS e a `0143`
de verdade. A conta bancaria da loja tem ensaio proprio, no `test_troca_da_conta_bancaria`. Os
dois ficam, por ordem alfabetica, depois dos ensaios de descida: deixam encomendas, e a `0030` recusa.

| Ramo do ticket | O ensaio |
|---|---|
| feliz | associado com `nao_prova`, o dono avisado, o cliente ouve que a loja confirma |
| validacao | nem imagem nem PDF: nao se associa, e pede-se outra vez |
| tempo esgotado | o ficheiro por descarregar associa-se, e diz-se que nao precisa de esperar |
| falha passageira | a falha desfaz tudo, e a mesma mensagem outra vez fica associada |
| falha permanente | paga ou expirada: nao se associa, e diz-se o estado |
| parcial | a imagem fica guardada quando a associacao falha |
| concorrente | dois ficheiros, os dois ligados |
"""

from __future__ import annotations

import asyncio
import datetime
import os
import re
import unittest
import uuid
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.verticais.vendedor import comprovativo_do_cliente as cc  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402
from kamba_agr.tls import pagamento_manual as pm  # noqa: E402
from kamba_agr.tls import pagamento_no_painel as pn  # noqa: E402
from tests_agr.test_segunda_pessoa import _ComDuasPessoas
from tests_pagamentos.base import VALOR

IBAN = "AO36004000006729503010102"


@dataclass(frozen=True)
class Mensagem:
    tenant_id: str
    contact_id: str
    conversation_id: str
    wamid: str
    type: str = "text"
    botao: str | None = None
    message_id: str | None = None
    persona: str = "cliente"
    vertical: str = "vendedor"

    @property
    def turn_id(self) -> str:
        return self.wamid


class _ComCliente(_ComDuasPessoas):
    com_prazo = False

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(
            self.semente.execute, "DELETE FROM platform.media_assets WHERE tenant_id = %s", (self.tenant,))
        self.conversas[self.comprador] = self.conversa(self.comprador)
        self.escritos: dict[str, str] = {}
        self.avisos: list[str] = []
        self.painel("ligada")

    def painel(self, valor: str) -> None:
        """A `KAMBA_CONFIRMAR_NO_PAINEL`: sem ela o dono nao tem a pagina do pagamento."""
        troca = mock.patch.dict(os.environ, {pn.VARIAVEL_DE_CONFIRMAR_NO_PAINEL: valor})
        troca.start()
        self.addCleanup(troca.stop)

    def mensagem(self, tipo: str = "text", *, texto: str | None = None, botao: str | None = None,
                 contacto: str | None = None) -> Mensagem:
        contacto = contacto or self.comprador
        if contacto not in self.conversas:
            self.conversas[contacto] = self.conversa(contacto)
        ident = str(uuid.uuid4()) if texto is not None else None
        if ident:
            self.escritos[ident] = texto
        return Mensagem(self.tenant, contacto, self.conversas[contacto], f"wamid.{uuid.uuid4().hex}", tipo, botao, ident)

    def ficheiro(self, texto: str | None = None, *, tipo: str = "image", estado: str = "armazenado",
                 contacto: str | None = None) -> tuple[Mensagem, str]:
        m = self.mensagem(tipo, texto=texto, contacto=contacto)
        asset = str(uuid.uuid4())
        guardado = estado == "armazenado"
        self.semente.execute(
            "INSERT INTO platform.media_assets (asset_id, tenant_id, contact_id, conversation_id, wamid, media_id, "
            "classe, estado, storage_ref, sha256, size) VALUES (%s, %s, %s, %s, %s, 'm', %s, %s, %s, %s, %s)",
            (asset, self.tenant, m.contact_id, m.conversation_id, m.wamid,
             "media_imagem" if tipo == "image" else "media_documento", estado,
             "ref" if guardado else None, "0" * 64 if guardado else None, 10 if guardado else None))
        return m, asset

    def tratar(self, *mensagens: Mensagem) -> cc.Tratado:
        return cc.tratar(
            self.app, mensagens, self.escritos, self.agora, incompletos=True, aviso=self.avisos.append,
            com_prazo=self.com_prazo)

    def tocar(self, botao: str) -> cc.Tratado:
        return self.tratar(self.mensagem("interactive", botao=botao))

    def paguei(self, cobranca: str | None = None) -> cc.Tratado:
        return self.tocar(f"paguei:{cobranca or self.cobranca}")

    def juntos(self, cobranca: str | None = None) -> list[str]:
        self.semente.execute(
            "SELECT evidencia_ref FROM platform.manual_confirmations WHERE charge_id = %s "
            "AND fase = 'comprovativo_cliente' ORDER BY id", (cobranca or self.cobranca,))
        return [x[0].removeprefix("nao_prova:") for x in self.semente.fetchall()]

    def ultima(self) -> str:
        return self.textos(self.comprador)[-1]

    def botoes(self) -> list[str]:
        self.semente.execute(
            "SELECT botoes FROM platform.agent_replies WHERE tenant_id = %s AND contact_id = %s "
            "ORDER BY criado_at DESC, reply_id LIMIT 1", (self.tenant, self.comprador))
        return [b["id"] for b in self.semente.fetchone()[0]]

    def outra_encomenda(self, *, a_nascer: bool = False) -> tuple[str, str]:
        encomenda = self.criar_encomenda(self.tenant, total_minor=VALOR)
        self.semente.execute("UPDATE platform.orders_mirror SET contact_id = %s WHERE id = %s", (self.comprador, encomenda))
        if not a_nascer:
            self._aguardar_pagamento(encomenda)
        self.nova = encomenda
        cobranca = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="manual", order_id=encomenda, amount_minor=VALOR)
        return cobranca, self.numero_de(encomenda)

    def dito_com(self, texto: str, numero: str | None = None) -> str:
        return cc.TEXTOS[texto].format(numero=numero or self.numero)

    def envelhecer(self, minutos: int = 61) -> None:
        """Passa o passo do pagamento (e o album): a tabela so aceita a mudanca do administrador."""
        self.semente.execute("ALTER TABLE platform.manual_confirmations DISABLE TRIGGER USER")
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = criado_at - make_interval(mins => %s) "
            "WHERE tenant_id = %s", (minutos, self.tenant))
        self.semente.execute("ALTER TABLE platform.manual_confirmations ENABLE TRIGGER USER")


class TestJaPaguei(_ComCliente):
    def test_o_toque_declara_e_pede_o_comprovativo_e_o_dono_e_avisado(self) -> None:
        tratado = self.paguei()
        self.assertEqual((len(tratado.wamids), tratado.declarado, tratado.anexo), (1, self.numero, None))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.ultima(), cc.TEXTOS["declarado_com_pedido"])
        self.assertEqual(sum(self.numero in t for t in self.textos(self.dono)), 1)

    def test_o_toque_e_o_texto_escrito_deixam_o_mesmo(self) -> None:
        self.paguei()
        pelo_toque = (self.estado(), [f[0] for f in self.fases(self.cobranca)])
        cobranca, numero = self.outra_encomenda()
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.escrito", numero, self.agora)
        self.assertEqual((self.estado(cobranca), [f[0] for f in self.fases(cobranca)]), pelo_toque)

    def test_o_toque_declara_a_cobranca_dele_e_nenhuma_outra(self) -> None:
        cobranca, _numero = self.outra_encomenda()
        self.paguei(cobranca)
        self.assertEqual((self.estado(), self.estado(cobranca)), ("emitida", "pendente_confirmacao"))

    def test_o_toque_numa_cobranca_que_ja_nao_esta_aberta_diz_o_estado(self) -> None:
        aberta, _numero = self.outra_encomenda()
        self.paguei()
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora)
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        pm.confirmar(self.app, self.tenant, self.dono, pendente, "wamid.confirma", VALOR, self.agora)
        self.assertIsNone(self.paguei().declarado)
        self.assertEqual(self.ultima(), self.dito_com("paga"))
        self.assertEqual(self.estado(aberta), "emitida")

    def test_pago_pela_outra_cobranca_do_pedido_diz_que_esta_pago(self) -> None:
        """KAM-555: o dinheiro entrou pela cobranca antiga, e esta anulou-se. Dizia «não registei nada»."""
        self.semente.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
        self.semente.execute("SELECT order_id FROM platform.payment_charges WHERE id = %s", (self.cobranca,))
        encomenda = self.semente.fetchone()[0]
        self.appendar(self.semente, self.cobranca, self.conta, "cobranca_cancelada", p_authn_method="sistema",
                      p_decisao="informativo", p_actor_kind="sistema")
        self.paguei()
        self.assertEqual(self.ultima(), self.dito_com("fechada"), "anulada e por pagar, fala com a loja")
        outra = self.criar_cobranca(self.tenant, self.conta, provider="manual", metodo="cod", referencia=None,
                                    order_id=encomenda, amount_minor=VALOR, tentativa=2)
        self.appendar(self.semente, outra, self.conta, "pagamento_confirmado", p_provider_event_id="rps:555")
        self.assertIsNone(self.paguei().declarado)
        self.assertEqual((self.ultima(), self.botoes()), (self.dito_com("paga"), ["falar_com_humano"]))
        self.tocar(f"anexo:{self.ficheiro()[1]}:{self.cobranca}")
        self.assertEqual((self.ultima(), self.estado()), (self.dito_com("paga"), "cancelada"))

    def test_o_toque_num_pedido_de_outra_pessoa_nao_o_mostra(self) -> None:
        self.tratar(self.mensagem("interactive", botao=f"paguei:{self.cobranca}", contacto=self.cliente))
        self.assertEqual(self.estado(), "emitida")
        self.assertEqual(self.textos(self.cliente), [cc.TEXTOS["sem_cobranca"]])

    def test_a_mesma_mensagem_outra_vez_nao_responde_duas_vezes(self) -> None:
        toque = self.mensagem("interactive", botao=f"paguei:{self.cobranca}")
        self.assertEqual(self.tratar(toque).wamids, self.tratar(toque).wamids)
        self.assertEqual(self.textos(self.comprador), [cc.TEXTOS["declarado_com_pedido"]])


class TestNoPasso(_ComCliente):
    def test_a_imagem_junta_se_como_nao_prova_e_nada_diz_pago(self) -> None:
        self.paguei()
        m, asset = self.ficheiro()
        self.assertIn(m.wamid, self.tratar(m).wamids)
        self.assertEqual(self.juntos(), [asset])
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.ultima(), self.dito_com("recebido"))
        self.assertEqual(self.textos(self.dono)[-1], cc.AVISO_AO_DONO.format(numero=self.numero))

    def test_sem_a_pagina_no_painel_nenhum_aviso_o_manda_la(self) -> None:
        """KAM-507: a 2026-12-26 o aviso mandava o dono a uma pagina que respondia 404."""
        for valor in ("", "desligada"):
            with self.subTest(valor=valor):
                self.painel(valor)
                antes = len(self.textos(self.dono))
                self.paguei()
                self.tratar(self.ficheiro()[0])
                self.envelhecer(1)
                self.tratar(self.ficheiro("segue o comprovativo")[0])
                novos = self.textos(self.dono)[antes:]
                self.assertEqual([a for a in novos if "painel" in a], [])
        self.assertIn(cc.AVISO_AO_DONO_SEM_PAINEL.format(numero=self.numero), self.textos(self.dono))

    def test_sem_a_pagina_no_painel_a_declaracao_com_ficheiro_tambem_nao(self) -> None:
        self.painel("")
        self.tratar(self.ficheiro("segue o comprovativo")[0])
        self.assertIn(pm.HA_COMPROVATIVO_SEM_PAINEL, self.textos(self.dono)[-1])

    def test_o_dono_continua_a_ter_de_escrever_o_valor(self) -> None:
        self.paguei()
        self.tratar(self.ficheiro()[0])
        self.assertEqual(self.dono_confirma(VALOR - 100).decisao, "rejeita")
        self.assertNotEqual(self.estado(), "paga")

    def test_um_pdf_vale_o_mesmo(self) -> None:
        self.paguei()
        m, asset = self.ficheiro(tipo="document")
        self.tratar(m)
        self.assertEqual((self.juntos(), self.ultima()), ([asset], self.dito_com("recebido")))

    def test_nem_imagem_nem_pdf_pede_outra_vez(self) -> None:
        self.paguei()
        # O `falhou` ja nao se repete: dizer «não precisa de enviar outra vez» deixava a loja sem ele.
        for m in (self.ficheiro(tipo="document", estado="rejeitado")[0], self.ficheiro(estado="falhou")[0],
                  self.mensagem("document")):
            self.assertEqual(len(self.tratar(m).wamids), 1)
            self.assertEqual(self.ultima(), cc.TEXTOS["outro_ficheiro"])
        self.assertEqual(self.juntos(), [])

    def test_por_descarregar_junta_se_na_mesma_e_ninguem_espera(self) -> None:
        self.paguei()
        m, asset = self.ficheiro(estado="pendente")
        self.tratar(m)
        self.assertEqual((self.juntos(), self.ultima()), ([asset], self.dito_com("adiado")))
        # Pode perder-se uma hora depois sem mais nenhuma mensagem: a resposta nao o da por entregue.
        self.assertIn("ainda não ficou guardado", self.ultima())
        self.assertIn("envie outra vez", self.ultima())
        self.assertEqual(self.avisos, ["associacao_adiada"])

    def test_dois_ficheiros_ficam_os_dois_e_um_album_tem_uma_resposta(self) -> None:
        self.paguei()
        (a, um), (b, dois) = self.ficheiro(), self.ficheiro()
        self.assertEqual(len(self.tratar(a, b).wamids), 2)
        self.assertEqual(set(self.juntos()), {um, dois})
        self.assertEqual(self.textos(self.comprador).count(self.dito_com("recebido")), 1)
        self.assertEqual(self.textos(self.dono).count(cc.AVISO_AO_DONO.format(numero=self.numero)), 1)

    def test_a_falha_desfaz_tudo_e_a_repeticao_junta(self) -> None:
        self.paguei()
        m, asset = self.ficheiro()
        with mock.patch.object(cc, "gravar_resposta", side_effect=RuntimeError("em baixo")):
            with self.assertRaises(RuntimeError):
                self.tratar(m)
        self.app.rollback()
        self.assertEqual(self.juntos(), [])
        self.semente.execute("SELECT estado FROM platform.media_assets WHERE asset_id = %s", (asset,))
        self.assertEqual(self.semente.fetchone()[0], "armazenado")
        self.tratar(m)
        self.assertEqual((self.juntos(), self.ultima()), ([asset], self.dito_com("recebido")))

    def test_ja_paga_nao_se_junta_e_diz_se(self) -> None:
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        m, _asset = self.ficheiro()
        self.assertEqual(len(self.tratar(m).wamids), 1)
        self.assertEqual((self.juntos(), self.ultima()), ([], self.dito_com("ficheiro_ja_paga")))
        self.assertEqual(self.botoes(), ["img:procurar", "falar_com_humano"], "pode ser a fotografia de outro produto")

    def test_ja_paga_um_album_tem_uma_resposta(self) -> None:
        """KAM-523: as fotografias em turnos seguidos, como a Meta as entrega, e as que vierem no mesmo."""
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        antes = len(self.textos(self.comprador))
        primeira, segunda, terceira = (self.ficheiro()[0] for _ in range(3))
        self.assertIn(primeira.wamid, self.tratar(primeira).wamids)
        self.assertEqual(len(self.tratar(segunda, terceira).wamids), 2, "as outras ficam tratadas, e caladas")
        self.assertEqual(len(self.textos(self.comprador)) - antes, 1)

    def test_fechada_sem_pagamento_um_album_tem_uma_resposta(self) -> None:
        self.paguei()
        # A encomenda e o registo dela numa so instrucao: a `semente` e *autocommit*.
        self.semente.execute(
            "DO $$ DECLARE v platform.orders_mirror; BEGIN "
            "UPDATE platform.orders_mirror SET estado = 'expirada', version = version + 1 WHERE id = "
            f"(SELECT order_id FROM platform.payment_charges WHERE id = '{self.cobranca}') RETURNING * INTO v; "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) "
            "VALUES (v.tenant_id, v.id, 'aguarda_pagamento', 'expirada', v.version, 'ensaio', 'sistema'); END $$")
        for _ in range(2):
            self.assertEqual(len(self.tratar(self.ficheiro()[0]).wamids), 1)
        self.assertEqual(self.textos(self.comprador).count(self.dito_com("fechada")), 1)
        self.assertEqual(self.botoes(), ["falar_com_humano", "img:procurar"])

    def test_ja_paga_o_mesmo_lote_outra_vez_nao_responde_de_novo(self) -> None:
        """O grafo falha noutra mensagem do lote, e a fila entrega-o outra vez passado o intervalo."""
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        lote = [self.ficheiro()[0] for _ in range(3)]
        for _ in range(2):
            self.assertEqual(len(self.tratar(*lote).wamids), 3)
            self.semente.execute("UPDATE platform.agent_replies SET criado_at = criado_at - interval '31 seconds' "
                                 "WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.textos(self.comprador).count(self.dito_com("ficheiro_ja_paga")), 1)

    def test_ja_paga_com_uma_legenda_ou_um_texto_ao_lado_responde_o_grafo(self) -> None:
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        for outra in (self.ficheiro("tem este em azul?")[0], self.mensagem(texto="tem este?")):
            with self.subTest(outra.type):
                self.assertEqual(self.tratar(outra, self.ficheiro()[0]).wamids, frozenset())
        self.assertNotIn(self.dito_com("ficheiro_ja_paga"), self.textos(self.comprador))

    def test_ja_paga_o_ficheiro_a_seguir_a_outra_resposta_tem_a_dele(self) -> None:
        """So o album se cala: depois de o cliente fazer outra coisa, ou passado o intervalo, responde-se."""
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        self.tratar(self.ficheiro()[0])
        self.paguei()
        self.assertEqual(self.ultima(), self.dito_com("paga"))
        self.tratar(self.ficheiro()[0])
        self.semente.execute("UPDATE platform.agent_replies SET criado_at = criado_at - interval '31 seconds' "
                             "WHERE tenant_id = %s", (self.tenant,))
        self.tratar(self.ficheiro()[0])
        self.assertEqual(self.textos(self.comprador).count(self.dito_com("ficheiro_ja_paga")), 3)

    def test_com_dois_pedidos_no_passo_pergunta_de_qual(self) -> None:
        cobranca, numero = self.outra_encomenda()
        self.paguei()
        self.paguei(cobranca)
        m, asset = self.ficheiro()
        self.tratar(m)
        self.assertEqual(self.ultima(), cc.TEXTOS["de_que_pedido"])
        self.assertEqual(set(self.botoes()), {f"anexo:{asset}:{self.cobranca}", f"anexo:{asset}:{cobranca}"})
        self.tocar(f"anexo:{asset}:{cobranca}")
        self.assertEqual((self.juntos(), self.juntos(cobranca)), ([], [asset]))
        self.assertEqual(self.ultima(), self.dito_com("recebido", numero))

    def test_o_pedido_escrito_responde_a_pergunta_e_so_a_ela(self) -> None:
        cobranca, numero = self.outra_encomenda()
        self.paguei()
        self.paguei(cobranca)
        sem_pergunta = self.mensagem(texto=numero)
        self.assertEqual(self.tratar(sem_pergunta), cc.Tratado())
        (a, um), (b, dois) = self.ficheiro(), self.ficheiro()
        self.tratar(a)
        self.tratar(b)
        self.assertEqual(self.textos(self.comprador).count(cc.TEXTOS["de_que_pedido"]), 1, "um album, uma pergunta")
        self.assertEqual(len(self.tratar(self.mensagem(texto=f"é do {numero.lower()}")).wamids), 1)
        self.assertEqual((self.juntos(), set(self.juntos(cobranca))), ([], {um, dois}))

    def test_uma_legenda_de_outro_assunto_segue_para_o_grafo(self) -> None:
        self.paguei()
        avisos = self.textos(self.dono)
        for legenda in ("quero esta em azul", "tem este em azul?"):
            m, asset = self.ficheiro(legenda)
            tratado = self.tratar(m)
            self.assertEqual((tratado.wamids, tratado.anexo), (frozenset(), f"anexo:{asset}:{self.cobranca}"))
        self.assertEqual((self.juntos(), self.textos(self.dono)), ([], avisos))
        # A do comprovativo verdadeiro continua a avisar.
        self.tratar(self.ficheiro()[0])
        self.assertEqual(len(self.textos(self.dono)), len(avisos) + 1)

    def test_o_undecimo_diz_que_a_loja_ja_tem_varios(self) -> None:
        self.paguei()
        for _ in range(10):
            self.tratar(self.ficheiro()[0])
        self.envelhecer(1)
        self.tratar(self.ficheiro()[0])
        self.assertEqual((len(self.juntos()), self.ultima()), (10, self.dito_com("cheio")))

    def test_o_undecimo_num_album_tambem_o_diz(self) -> None:
        self.paguei()
        for _ in range(11):
            self.tratar(self.ficheiro()[0])
        self.assertEqual((len(self.juntos()), self.ultima()), (10, self.dito_com("cheio")))


class TestComOutroPedidoANascer(_ComCliente):
    """KAM-535: o segundo pedido ja tem cobranca, e ainda nao espera pagamento."""

    def setUp(self) -> None:
        super().setUp()
        self.nova_cobranca, self.novo_numero = self.outra_encomenda(a_nascer=True)

    def perguntou(self, asset: str) -> None:
        self.assertEqual(self.ultima(), cc.TEXTOS["de_que_pedido"])
        self.assertEqual(
            set(self.botoes()), {f"anexo:{asset}:{self.cobranca}", f"anexo:{asset}:{self.nova_cobranca}"})
        self.assertEqual((self.juntos(), self.juntos(self.nova_cobranca)), ([], []))
        self.assertEqual(self.estado(), "emitida")

    def test_a_legenda_que_o_diz_pergunta_de_qual(self) -> None:
        m, asset = self.ficheiro("segue o comprovativo")
        self.tratar(m)
        self.perguntou(asset)

    def test_o_botao_da_imagem_solta_nao_escolhe_por_ele(self) -> None:
        m, asset = self.ficheiro()
        self.assertEqual(self.tratar(m).anexo, f"anexo:{asset}")
        self.tocar(f"anexo:{asset}")
        self.perguntou(asset)

    def test_o_toque_no_que_nasce_volta_a_perguntar_e_depois_junta(self) -> None:
        m, asset = self.ficheiro("segue o comprovativo")
        self.tratar(m)
        self.tocar(f"anexo:{asset}:{self.nova_cobranca}")
        self.assertEqual(self.textos(self.comprador).count(cc.TEXTOS["de_que_pedido"]), 2, "o toque teve resposta")
        self.perguntou(asset)
        self._aguardar_pagamento(self.nova)
        self.tocar(f"anexo:{asset}:{self.nova_cobranca}")
        self.assertEqual((self.juntos(), self.juntos(self.nova_cobranca)), ([], [asset]))
        self.assertEqual(self.estado(), "emitida")

    def test_o_numero_na_legenda_escolhe(self) -> None:
        m, asset = self.ficheiro(f"comprovativo do pedido {self.numero}")
        self.tratar(m)
        self.assertEqual((self.juntos(), self.juntos(self.nova_cobranca)), ([asset], []))
        self.envelhecer(1)
        m, asset = self.ficheiro(f"comprovativo do pedido {self.novo_numero}")
        self.tratar(m)
        self.assertEqual(self.ultima(), cc.TEXTOS["de_que_pedido"])
        self.assertEqual(self.botoes(), [f"anexo:{asset}:{self.nova_cobranca}"])

    def test_com_o_primeiro_ja_pago_nao_se_responde_por_ele(self) -> None:
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        m, asset = self.ficheiro()
        self.assertEqual(self.tratar(m), cc.Tratado(anexo=f"anexo:{asset}:{self.nova_cobranca}"))

    def test_os_que_ja_se_podem_escolher_vem_primeiro(self) -> None:
        abertas = {self.cobranca, self.outra_encomenda()[0], self.outra_encomenda()[0]}
        m, asset = self.ficheiro("segue o comprovativo")
        self.tratar(m)
        self.assertEqual(set(self.botoes()), {f"anexo:{asset}:{c}" for c in abertas})

    def test_quem_acabou_de_declarar_o_primeiro_junta_a_esse(self) -> None:
        self.paguei()
        m, asset = self.ficheiro()
        self.tratar(m)
        self.assertEqual((self.juntos(), self.juntos(self.nova_cobranca)), ([asset], []))


class TestComUmFechadoPorPrazoAoLado(_ComCliente):
    """KAM-584: o ficheiro pode ser do pedido que fechou, e juntava-se ao outro, declarando-o."""

    com_prazo = True

    def setUp(self) -> None:
        super().setUp()
        self.aberta, self.numero_aberto = self.outra_encomenda()
        self.semente.execute(
            "UPDATE platform.payment_charges SET estado = 'expirada', valid_until = %s WHERE id = %s",
            (self.agora + datetime.timedelta(hours=1), self.cobranca))

    def perguntou(self, asset: str) -> None:
        self.assertEqual(self.ultima(), self.dito_com("de_que_pedido"))
        self.assertEqual(self.botoes(), [f"anexo:{asset}:{c}" for c in (self.cobranca, self.aberta)])
        self.assertEqual((self.juntos(self.aberta), self.estado(self.aberta)), ([], "emitida"))

    def test_a_legenda_pergunta_e_cada_toque_vale_o_seu(self) -> None:
        m, asset = self.ficheiro("já paguei")
        self.tratar(m)
        self.perguntou(asset)
        self.tocar(f"anexo:{asset}:{self.cobranca}")
        self.assertEqual(self.ultima(), self.dito_com("fechada"))
        self.assertEqual(self.estado(self.aberta), "emitida")
        self.tocar(f"anexo:{asset}:{self.aberta}")
        self.assertEqual((self.juntos(self.aberta), self.estado(self.aberta)), ([asset], "pendente_confirmacao"))

    def test_a_imagem_solta_nao_leva_o_pedido_no_botao(self) -> None:
        m, asset = self.ficheiro()
        botao = self.tratar(m).anexo
        self.assertEqual(botao, f"anexo:{asset}")
        self.tocar(botao)
        self.perguntou(asset)

    def test_o_numero_na_legenda_escolhe(self) -> None:
        m, asset = self.ficheiro(f"já paguei o {self.numero_aberto}")
        self.tratar(m)
        self.assertEqual(self.juntos(self.aberta), [asset])

    def test_quem_acabou_de_declarar_o_aberto_junta_a_esse(self) -> None:
        self.paguei(self.aberta)
        m, asset = self.ficheiro()
        self.tratar(m)
        self.assertEqual(self.juntos(self.aberta), [asset])

    def test_o_que_fechou_antes_de_nascer_o_outro_nao_conta(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_charges SET valid_until = criado_at - interval '1 minute' WHERE id = %s",
            (self.cobranca,))
        m, asset = self.ficheiro("já paguei")
        self.tratar(m)
        self.assertEqual(self.juntos(self.aberta), [asset])

    def test_sem_a_flag_fica_como_estava(self) -> None:
        self.com_prazo = False
        m, asset = self.ficheiro("já paguei")
        self.tratar(m)
        self.assertEqual(self.juntos(self.aberta), [asset])


class TestOQueOChrPergunta(_ComCliente):
    """O CHR so guarda um PDF com uma transferencia por pagar: a mesma resposta que o AGR da."""

    SQL = re.sub(
        r"\$\d", "%s",
        re.search(
            r"SQL_TRANSFERENCIA_POR_PAGAR = `(.*?)`;",
            (Path(__file__).resolve().parents[2] / "packages/core-ts/src/chr/consultas.ts").read_text(encoding="utf-8"),
            re.DOTALL,
        )[1],
    )

    def por_pagar(self, contacto: str) -> bool:
        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(self.SQL, (self.tenant, contacto))
            chr_ = cursor.fetchone()[0]
            cursor.execute(cc.SQL_COBRANCAS, (0, self.tenant, contacto, pm.PROVIDER_MANUAL, pm.METODO_EM_NUMERARIO))
            self.assertEqual(chr_, any(linha[4] for linha in cursor.fetchall()))
        return chr_

    def test_so_com_uma_transferencia_por_pagar_e_do_proprio(self) -> None:
        self.assertTrue(self.por_pagar(self.comprador))
        self.assertFalse(self.por_pagar(self.dono))
        novo = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.contacts (contact_id, tenant_id) VALUES (%s, %s)", (novo, self.tenant))
        self.addCleanup(
            self.semente.execute,
            "UPDATE platform.contacts SET merged_into = NULL, merged_at = NULL WHERE contact_id = %s", (self.comprador,))
        self.semente.execute(
            "UPDATE platform.contacts SET merged_into = %s, merged_at = now() WHERE contact_id = %s",
            (novo, self.comprador))
        self.assertTrue(self.por_pagar(novo))
        self.semente.execute("UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s", (self.cobranca,))
        self.assertFalse(self.por_pagar(novo))


class TestForaDoPasso(_ComCliente):
    def test_a_imagem_segue_para_o_grafo_com_o_botao_da_cobranca(self) -> None:
        m, asset = self.ficheiro()
        tratado = self.tratar(m)
        self.assertEqual((tratado.wamids, tratado.anexo), (frozenset(), f"anexo:{asset}:{self.cobranca}"))
        self.assertEqual((self.juntos(), self.textos(self.comprador)), ([], []))
        # O toque junta e declara, que ainda ninguem tinha dito que pagou.
        self.assertEqual(self.tocar(tratado.anexo).declarado, self.numero)
        self.assertEqual((self.juntos(), self.estado()), ([asset], "pendente_confirmacao"))
        self.assertIn(pm.HA_COMPROVATIVO, self.textos(self.dono)[-1])

    def test_passada_uma_hora_ja_nao_e_o_passo(self) -> None:
        self.paguei()
        self.envelhecer()
        m, asset = self.ficheiro()
        self.assertEqual(self.tratar(m), cc.Tratado(anexo=f"anexo:{asset}:{self.cobranca}"))

    def test_sem_cobranca_aberta_nao_ha_botao(self) -> None:
        m, _asset = self.ficheiro(contacto=self.cliente)
        self.assertEqual(self.tratar(m), cc.Tratado())

    def test_em_numerario_nao_ha_botao(self) -> None:
        self.semente.execute("UPDATE platform.payment_charges SET metodo = 'cod' WHERE id = %s", (self.cobranca,))
        self.assertEqual(self.tratar(self.ficheiro()[0]), cc.Tratado())

    def test_um_pdf_pergunta_se_aqui(self) -> None:
        m, asset = self.ficheiro(tipo="document")
        self.assertEqual(len(self.tratar(m).wamids), 1)
        self.assertEqual(self.ultima(), cc.TEXTOS["o_que_e"])
        self.assertEqual(self.botoes(), [f"anexo:{asset}:{self.cobranca}", "falar_com_humano"])

    def test_a_legenda_que_o_diz_junta_e_declara(self) -> None:
        for legenda in ("segue o comprovativo", "já paguei, pode ver?"):
            with self.subTest(legenda):
                m, asset = self.ficheiro(legenda)
                self.tratar(m)
                self.assertIn(asset, self.juntos())
                self.assertEqual(self.estado(), "pendente_confirmacao")
                self.envelhecer(1)

    def test_o_aviso_da_declaracao_fala_do_ficheiro_e_o_segundo_nao_da_outro(self) -> None:
        self.tratar(self.ficheiro("segue o comprovativo")[0])
        avisos = self.textos(self.dono)
        self.assertIn(pm.HA_COMPROVATIVO, avisos[-1])
        self.envelhecer(1)
        self.tratar(self.ficheiro()[0])
        self.assertEqual((len(self.juntos()), self.textos(self.dono)), (2, avisos))

    def test_escrito_por_extenso_vale_o_toque(self) -> None:
        m, asset = self.ficheiro()
        self.tratar(m)
        self.assertEqual(len(self.tratar(self.mensagem(texto="É um comprovativo")).wamids), 1)
        self.assertEqual(self.juntos(), [asset])
        # Ja nao ha nenhum por juntar: segue como conversa.
        self.assertEqual(self.tratar(self.mensagem(texto="é o comprovativo")).wamids, frozenset())

    def test_o_toque_antigo_numa_cobranca_fechada_nao_junta_a_outra(self) -> None:
        cobranca, _numero = self.outra_encomenda()
        _m, asset = self.ficheiro()
        self.paguei()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.dono_confirma()
        self.tocar(f"anexo:{asset}:{self.cobranca}")
        self.assertEqual(self.ultima(), self.dito_com("paga"))
        self.assertEqual((self.juntos(), self.juntos(cobranca)), ([], []))

    def test_o_texto_ao_lado_declara_no_grafo_e_a_imagem_junta_se_calada(self) -> None:
        m, asset = self.ficheiro()
        texto = self.mensagem(texto="já paguei")
        tratado = self.tratar(m, texto)
        self.assertEqual((tratado.wamids, tratado.declarado), (frozenset({m.wamid}), None))
        self.assertEqual((self.juntos(), self.textos(self.comprador)), ([asset], []))

    def test_com_outro_pedido_ja_declarado_o_texto_ao_lado_e_que_diz_de_qual_e(self) -> None:
        cobranca, numero = self.outra_encomenda()
        self.paguei()
        m, asset = self.ficheiro()
        self.tratar(m, self.mensagem(texto=f"já paguei o pedido {numero}"))
        self.assertEqual((self.juntos(), self.juntos(cobranca)), ([], [asset]))
        self.envelhecer(1)
        outro, _asset = self.ficheiro()
        self.tratar(outro, self.mensagem(texto="já paguei"))
        self.assertEqual((self.juntos(), self.juntos(cobranca)), ([], [asset]), "sem o numero, pergunta-se")
        self.assertEqual(self.ultima(), cc.TEXTOS["de_que_pedido"])

    def test_o_que_diz_o_que_e_vale_para_a_imagem_do_mesmo_lote(self) -> None:
        for depois in (lambda: (self.mensagem(texto="é o comprovativo"), None), lambda: self.ficheiro("segue o comprovativo")):
            m, asset = self.ficheiro()
            segunda, outro = depois()
            antes = len(self.textos(self.comprador))
            tratado = self.tratar(m, segunda)
            self.assertEqual((tratado.wamids, tratado.anexo), (frozenset({m.wamid, segunda.wamid}), None))
            self.assertLessEqual({asset, outro} - {None}, set(self.juntos()))
            self.assertEqual(len(self.textos(self.comprador)), antes + 1)
            self.envelhecer(1)


class TestAPorta(_ComCliente):
    def porta(self, abrir) -> cc.PortaDoComprovativo:
        return cc.PortaDoComprovativo(abrir, aviso=self.avisos.append, aviso_ao_dono=lambda _m: None)

    def test_uma_conversa_normal_nao_vai_a_base(self) -> None:
        abrir = mock.Mock(side_effect=AssertionError("foi a base"))
        m = self.mensagem(texto="quero uma camisa")
        dono = self.mensagem("image", contacto=self.dono)
        dono = Mensagem(**{**{c: getattr(dono, c) for c in dono.__dataclass_fields__}, "persona": "dono"})
        for uma in (m, dono):
            self.assertEqual(asyncio.run(self.porta(abrir).tratar([uma], self.escritos)), cc.Tratado())

    def test_a_falha_sobe_e_fica_registada(self) -> None:
        with self.assertRaises(ConnectionError):
            asyncio.run(self.porta(mock.Mock(side_effect=ConnectionError)).tratar([self.mensagem("image")], {}))
        self.assertEqual(self.avisos, ["tentativa"])

    def test_pela_ligacao_dela(self) -> None:
        m, asset = self.ficheiro("comprovativo")
        tratado = asyncio.run(self.porta(lambda: ligacao_mod.ligar("app")).tratar([m], self.escritos))
        self.assertEqual((tratado.wamids, self.juntos()), (frozenset({m.wamid}), [asset]))


if __name__ == "__main__":
    unittest.main()
