"""Os avisos ao dono, contra a base (KAM-434).

O que so a base diz: a tranca entre duas entregas, a chave unica por evento e destinatario, os
`GRANT` da `held_notices` para as linhas do dono, e que cada consulta do `ao_dono.py` corre.

Um caso por ramo da ramificacao do ticket, e um por modo da conversa do cliente.

O nome poe-no depois do `test_draft_decisions` e do `test_idempotencia`, como o `test_pagamento_manual`:
as encomendas com pagamento ficam na base (o ledger e imutavel), e com elas a descida deles recusa-se.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
import json
import re
import threading
import types
import uuid
from pathlib import Path
from unittest import mock

import ligacao as ligacao_mod
from tests import factories
from tests_agr.base import ComAgr  # noqa: F401 — poe o `libs/` e o AGR no caminho
from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import ComConfirmacaoManual

from kamba_agr.contexto import PERSONA_CLIENTE, PERSONA_DONO  # noqa: E402
from kamba_agr.eventos import ao_dono as ad  # noqa: E402
from kamba_agr.eventos import guardados as g  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402
from kamba_core.eventos import Adiar  # noqa: E402

CONSUMIDOR = "agr_vendedor"
RAIZ = Path(__file__).resolve().parents[2]
DA_RESPOSTA = "packages/core-ts/src/resposta/sql.ts"
DO_PAINEL = "services/onboarding-web/src/painel/avisos_ao_dono.ts"


def sql_ts(ficheiro: str, nome: str, valores: tuple) -> tuple[str, tuple]:
    """A instrucao que o TypeScript envia, com os `$n` na forma do `pg8000`."""
    texto = re.search(rf"{nome} = `(.*?)`", (RAIZ / ficheiro).read_text(encoding="utf-8"), re.S)[1]
    ordem = [int(n) - 1 for n in re.findall(r"\$(\d)", texto)]
    return re.sub(r"\$\d", "%s", texto), tuple(valores[i] for i in ordem)


LINHAS = [
    {"sku": "VESTIDO-AZUL", "nome": "Vestido azul", "qty": 2, "preco_minor": 500_000},
    {"sku": "CINTO", "nome": "Cinto", "qty": 1, "preco_minor": 250_000},
]


class _ComLoja(ComConfirmacaoManual):
    """Uma loja com dono de janela aberta, uma encomenda com linhas e o assistente ligado."""

    def setUp(self) -> None:
        super().setUp()
        self.canal = factories.canal(self.semente, self.tenant)
        self.semente.execute(
            "UPDATE platform.contacts SET papel = 'dono' WHERE tenant_id = %s AND contact_id = %s",
            (self.tenant, self.dono),
        )
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", (self.encomenda,)
        )
        self.comprador = self.semente.fetchone()[0]
        self.conversa_do_dono = self.conversa(self.dono)
        self.conversa_do_cliente = self.conversa(self.comprador)
        self.linhas(self.encomenda, LINHAS)
        self.agora = datetime.datetime.now(datetime.UTC)
        self.suprimidos: list[str] = []
        self.contados: list[str] = []
        self.avisos = ad.AvisosAoDono(
            lambda: ligacao_mod.ligar("app"),
            metricas=types.SimpleNamespace(contar=lambda _m, d: self.contados.append(d)),
            aviso=self.suprimidos.append,
            relogio=lambda: self.agora,
        )
        # Corre antes do `_limpar_confirmacoes`: a conversa e a resposta prendem o contacto.
        self.addCleanup(self._limpar_avisos)

    def _limpar_avisos(self) -> None:
        for tabela in ("held_notices", "agent_replies", "offer_terms", "conversations", "tenant_channels",
                       "events_log"):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    # ------------------------------------------------------------- sementes

    def conversa(self, contacto: str, *, horas: float | None = 24) -> str:
        conversa = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id, mode, "
            " last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, %s, 'bot', now(), now() + make_interval(secs => %s))",
            (conversa, self.tenant, contacto, self.canal, horas * 3600),
        )
        return conversa

    def janela(self, horas: float) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() + make_interval(secs => %s) "
            "  - interval '24 hours', window_expires_at = now() + make_interval(secs => %s) WHERE id = %s",
            (horas * 3600, horas * 3600, self.conversa_do_dono),
        )

    def modo(self, conversa: str, modo: str) -> None:
        self.semente.execute("UPDATE platform.conversations SET mode = %s WHERE id = %s", (modo, conversa))

    def linhas(self, encomenda: str, linhas: list[dict]) -> None:
        self.semente.execute(
            "UPDATE platform.orders_mirror SET lines_snapshot = %s::jsonb WHERE id = %s",
            (json.dumps(linhas), encomenda),
        )

    def artigo(self, sku: str, *, stock: int, nome: str = "Vestido azul") -> None:
        self.semente.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, "
            " stock_quantidade) VALUES (%s, %s, %s, 'fixo', 100, 'publicado', %s)",
            (self.tenant, sku, nome, stock),
        )

    def arquivar(self, evento: str, tipo: str, payload: dict) -> None:
        self.semente.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
            " agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
            "VALUES (%s, %s, 1, %s, 'order', %s, 1, now(), now(), 'nenhuma', %s::jsonb)",
            (evento, tipo, self.tenant, evento, json.dumps({"payload": payload})),
        )

    def evento(self, tipo: str, encomenda: str | None = None, payload: dict | None = None,
               *, id: str | None = None, ha_s: float = 0) -> str:
        """O evento registado como o consumo o regista. `ha_s` recua a hora em que chegou."""
        evento = id or str(uuid.uuid4())
        if payload is not None:
            self.arquivar(evento, tipo, payload)
        envelope = types.SimpleNamespace(
            id=evento, tenant_id=self.tenant, tipo=tipo,
            payload=payload or ({"order_id": encomenda} if encomenda else {}),
            agregado=types.SimpleNamespace(tipo="order", id=encomenda) if encomenda
            else types.SimpleNamespace(tipo="offer", id=evento),
        )
        with mock.patch.object(ad, "pedido_do_evento", lambda _e: encomenda):
            self.avisos.guardar(consumidor=CONSUMIDOR, envelope=envelope)
        if ha_s:
            self.semente.execute(
                "UPDATE platform.held_notices SET criado_at = criado_at - make_interval(secs => %s) "
                "WHERE event_id = %s", (ha_s, evento),
            )
        return evento

    # ------------------------------------------------------------- portas

    def avisar(self, *, tentativa: int = 1):
        ligacao = ligacao_mod.ligar("app")
        try:
            with tenant_guard.tx(ligacao, self.tenant) as cursor:
                bd = types.SimpleNamespace(cursor=lambda: cursor)
                return self.avisos.avisar(bd=bd, tenant_id=self.tenant, tentativa=tentativa)
        finally:
            ligacao.close()

    def volta(self, persona: str = PERSONA_DONO) -> int:
        invocacao = types.SimpleNamespace(persona=persona, tenant_id=self.tenant)
        return asyncio.run(self.avisos.ao_dono_escrever(invocacao))

    def mensagens(self) -> list[str]:
        self.semente.execute(
            "SELECT texto FROM platform.agent_replies WHERE tenant_id = %s ORDER BY criado_at, reply_id",
            (self.tenant,),
        )
        return [t for (t,) in self.semente.fetchall()]

    def estado(self, evento: str) -> tuple[str, str]:
        self.semente.execute(
            "SELECT estado, motivo FROM platform.held_notices WHERE event_id = %s AND destinatario = 'dono'",
            (evento,),
        )
        return tuple(self.semente.fetchone())

    def numero(self, encomenda: str) -> str:
        self.semente.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return self.semente.fetchone()[0]


class TestORamoFeliz(_ComLoja):
    def test_a_encomenda_nova_leva_numero_e_linhas_sem_o_valor(self) -> None:
        evento = self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono", 1))
        [texto] = self.mensagens()
        self.assertIn(f"Novo pedido: {self.numero(self.encomenda)}", texto)
        self.assertIn("2 x Vestido azul", texto)
        self.assertIn("1 x Cinto", texto)
        # E o que o dono tem de ler no banco e escrever: dito aqui, copiava-se daqui.
        self.assertNotIn(ad.kz_display(VALOR), texto)
        self.assertNotIn("Kz", texto)
        self.assertIn("Ainda por pagar.", texto)
        self.assertEqual(self.estado(evento), ("enviado", "avisado"))

    def test_a_mensagem_vai_para_a_conversa_do_dono(self) -> None:
        self.evento("order.created", self.encomenda)
        self.avisar()
        self.semente.execute(
            "SELECT conversation_id::text, contact_id::text FROM platform.agent_replies WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.assertEqual(tuple(self.semente.fetchone()), (self.conversa_do_dono, self.dono))

    def test_o_pagamento_leva_o_valor_do_evento(self) -> None:
        self.evento("payment.confirmed", self.encomenda, {"order_id": self.encomenda, "valor_minor": 100_000})
        self.assertEqual(self.avisar(), ("dono", 1))
        [texto] = self.mensagens()
        self.assertEqual(
            texto, f"Pagamento confirmado do pedido {self.numero(self.encomenda)}: {ad.kz_display(100_000)}."
        )

    def test_a_encomenda_e_o_pagamento_dela_sao_um_so_aviso(self) -> None:
        self.evento("order.created", self.encomenda)
        self.evento("payment.confirmed", self.encomenda, {"order_id": self.encomenda, "valor_minor": VALOR})
        self.assertEqual(self.avisar(), ("dono", 2))
        [texto] = self.mensagens()
        self.assertIn("Já está pago.", texto)
        self.assertNotIn("Pagamento confirmado", texto)

    def test_o_stock_baixo_leva_o_numero_de_agora(self) -> None:
        self.artigo("VESTIDO-AZUL", stock=3)
        self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 4})
        self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(self.mensagens(), ["Stock baixo: Vestido azul. Disponível: 3."])

    def test_sem_nada_disponivel_diz_esgotado(self) -> None:
        self.artigo("VESTIDO-AZUL", stock=0)
        self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 0})
        self.avisar()
        self.assertEqual(self.mensagens(), ["Esgotado: Vestido azul."])


class TestOModoDaConversaDoCliente(_ComLoja):
    def test_o_dono_sabe_da_encomenda_em_qualquer_modo_do_cliente(self) -> None:
        for modo in ("bot", "humano", "pausada", "dono"):
            with self.subTest(modo=modo):
                self.modo(self.conversa_do_cliente, modo)
                self.semente.execute("DELETE FROM platform.held_notices WHERE tenant_id = %s", (self.tenant,))
                antes = len(self.mensagens())
                evento = self.evento("order.created", self.encomenda, ha_s=ad.PERIODO_S)
                self.assertEqual(self.avisar(), ("dono", 1))
                self.assertEqual(len(self.mensagens()), antes + 1)
                self.assertEqual(self.estado(evento)[0], "enviado")


class TestPorAceitar(_ComLoja):
    """KAM-432: o pedido que espera pela loja leva as opcoes, e nao espera pelo dono ocupado."""

    def por_aceitar(self, encomenda: str, estado: str = "pendente") -> None:
        self.semente.execute(
            "UPDATE platform.orders_mirror SET confirmacao_dono = %s, "
            " confirmacao_dono_ate = '2026-12-28T14:30:00Z' WHERE id = %s", (estado, encomenda))
        # O `downgrade` da 0166 recusa um prazo da loja, e o `test_passo_da_venda` desce por ela a seguir.
        self.addCleanup(
            self.semente.execute,
            "UPDATE platform.orders_mirror SET confirmacao_dono_ate = NULL WHERE id = %s", (encomenda,))

    def opcoes(self) -> tuple[list, list]:
        self.semente.execute(
            "SELECT botoes, lista FROM platform.agent_replies WHERE tenant_id = %s ORDER BY criado_at DESC LIMIT 1",
            (self.tenant,))
        botoes, lista = self.semente.fetchone()
        return botoes or [], lista or []

    def test_um_so_leva_as_linhas_o_prazo_e_os_dois_botoes_sem_o_valor(self) -> None:
        self.por_aceitar(self.encomenda)
        evento = self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono", 1))
        [texto] = self.mensagens()
        numero = self.numero(self.encomenda)
        for parte in (f"Novo pedido por aceitar: {numero}", "2 x Vestido azul", "1 x Cinto",
                      "28/12/2026 às 15h30", f"aceitar {numero}"):
            self.assertIn(parte, texto)
        self.assertNotIn("Kz", texto)
        self.assertNotIn("por pagar", texto)
        botoes, lista = self.opcoes()
        self.assertEqual(lista, [])
        for opcao in ("sim", "nao"):
            self.assertIn(f"aprov:{opcao}:{self.encomenda}", json.dumps(botoes))
        self.assertEqual(self.estado(evento), ("enviado", "avisado"))

    def test_varios_levam_uma_lista(self) -> None:
        outra = self.criar_encomenda(self.tenant)
        for encomenda in (self.encomenda, outra):
            self.por_aceitar(encomenda)
            self.evento("order.created", encomenda)
        self.assertEqual(self.avisar(), ("dono", 2))
        botoes, lista = self.opcoes()
        self.assertEqual(botoes, [])
        for encomenda in (self.encomenda, outra):
            self.assertIn(encomenda, json.dumps(lista))

    def test_nao_espera_pelo_dono_que_responde_a_um_cliente(self) -> None:
        self.por_aceitar(self.encomenda)
        self.modo(self.conversa_do_cliente, "dono")
        self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono", 1))

    def test_a_que_ja_teve_resposta_no_painel_nao_volta_a_perguntar(self) -> None:
        for estado in ("confirmada", "recusada"):
            with self.subTest(estado=estado):
                encomenda = self.criar_encomenda(self.tenant)
                self.por_aceitar(encomenda, estado)
                evento = self.evento("order.created", encomenda)
                self.assertEqual(self.avisar(), ("dono", 0))
                self.assertEqual(self.estado(evento)[0], "calado")
        self.assertEqual(self.mensagens(), [])

    def test_com_a_janela_fechada_fica_por_dar_e_sai_com_os_botoes(self) -> None:
        self.por_aceitar(self.encomenda)
        self.janela(-1)
        self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono_pendente", 1))
        self.janela(24)
        self.assertEqual(self.volta(), 1)
        self.assertIn(f"aprov:sim:{self.encomenda}", json.dumps(self.opcoes()[0]))


class TestAJanelaFechada(_ComLoja):
    """O ramo permanente: nada sai por WhatsApp, e fica por dar ate o dono voltar."""

    def test_fica_por_dar_e_sai_quando_o_dono_escreve(self) -> None:
        self.janela(-1)
        evento = self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono_pendente", 1))
        self.assertEqual(self.mensagens(), [])
        self.assertEqual(self.estado(evento), ("guardado", "janela_fechada"))
        self.assertEqual(self.suprimidos, ["aviso_ao_dono_janela_fechada"])
        self.assertEqual(self.contados, [])

        self.janela(24)
        self.assertEqual(self.volta(PERSONA_CLIENTE), 0)
        self.assertEqual(self.mensagens(), [])
        self.assertEqual(self.volta(), 1)
        self.assertEqual(len(self.mensagens()), 1)
        self.assertEqual(self.estado(evento), ("enviado", "avisado"))
        self.assertEqual(self.contados, ["dono"])
        # E uma segunda mensagem do dono nao o repete.
        self.assertEqual(self.volta(), 0)
        self.assertEqual(len(self.mensagens()), 1)

    def test_os_avisos_de_um_dia_saem_numa_so_mensagem(self) -> None:
        self.janela(-1)
        outra = self.criar_encomenda(self.tenant)
        self.linhas(outra, LINHAS[:1])
        for encomenda in (self.encomenda, outra):
            self.evento("order.created", encomenda)
            self.avisar()
        self.janela(24)
        self.assertEqual(self.volta(), 2)
        [texto] = self.mensagens()
        self.assertTrue(texto.startswith("Tem 2 avisos da sua loja."), texto)
        self.assertIn(self.numero(self.encomenda), texto)
        self.assertIn(self.numero(outra), texto)

    def test_uma_encomenda_cancelada_entretanto_diz_que_foi(self) -> None:
        evento = self.evento("order.created", self.encomenda)
        with mock.patch.object(
            ad, "_ler_encomendas",
            lambda *_: {self.encomenda: ad._Encomenda("ES000001", "cancelada", VALOR, ())},
        ):
            self.avisar()
        self.assertEqual(self.mensagens(), ["O pedido ES000001 entrou, mas entretanto foi cancelado."])
        self.assertEqual(self.estado(evento)[0], "enviado")


class TestAValidacao(_ComLoja):
    def test_loja_sem_dono_registado_nao_envia_e_diz_que_falta_o_contacto(self) -> None:
        self.semente.execute(
            "UPDATE platform.contacts SET papel = 'cliente' WHERE contact_id = %s", (self.dono,)
        )
        evento = self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono_pendente", 1))
        self.assertEqual(self.mensagens(), [])
        self.assertEqual(self.estado(evento), ("guardado", "sem_contacto_do_dono"))

    def test_dono_registado_que_nunca_escreveu_e_outro_motivo(self) -> None:
        self.semente.execute("DELETE FROM platform.conversations WHERE id = %s", (self.conversa_do_dono,))
        evento = self.evento("order.created", self.encomenda)
        self.avisar()
        self.assertEqual(self.estado(evento), ("guardado", "dono_sem_conversa"))

    def test_a_conversa_do_dono_com_um_colega_espera(self) -> None:
        self.modo(self.conversa_do_dono, "humano")
        evento = self.evento("order.created", self.encomenda)
        self.avisar()
        self.assertEqual(self.estado(evento), ("guardado", "dono_fora_do_assistente"))


class TestJuntar(_ComLoja):
    def test_com_o_dono_a_responder_ao_cliente_os_avisos_esperam_e_juntam_se(self) -> None:
        self.modo(self.conversa_do_cliente, "dono")
        outra = self.criar_encomenda(self.tenant)
        primeiro = self.evento("order.created", self.encomenda)
        with self.assertRaises(Adiar) as espera:
            self.avisar()
        self.assertTrue(0 < espera.exception.segundos <= ad.PERIODO_S)
        self.assertEqual(self.estado(primeiro), ("guardado", "por_enviar"))
        segundo = self.evento("order.created", outra)
        with self.assertRaises(Adiar):
            self.avisar()
        self.assertEqual(self.mensagens(), [])
        self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)
        self.assertEqual(self.avisar(tentativa=2), ("dono", 2))
        self.assertEqual(len(self.mensagens()), 1)
        self.assertEqual({self.estado(e)[0] for e in (primeiro, segundo)}, {"enviado"})

    def test_a_seguir_a_um_aviso_o_proximo_espera_pelo_periodo(self) -> None:
        self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(), ("dono", 1))
        self.evento("order.created", self.criar_encomenda(self.tenant))
        with self.assertRaises(Adiar):
            self.avisar()
        self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)
        self.assertEqual(self.avisar(), ("dono", 1))

    def test_a_ultima_tentativa_ja_nao_espera(self) -> None:
        self.modo(self.conversa_do_cliente, "dono")
        self.evento("order.created", self.encomenda)
        self.assertEqual(self.avisar(tentativa=ad.ULTIMA_ESPERA + 1), ("dono", 1))

    def test_muitas_encomendas_passam_a_uma_linha_cada(self) -> None:
        for _ in range(ad.TECTO_COM_LINHAS + 1):
            encomenda = self.criar_encomenda(self.tenant)
            self.linhas(encomenda, LINHAS)
            self.evento("order.created", encomenda)
        self.assertEqual(self.avisar(), ("dono", 6))
        [texto] = self.mensagens()
        self.assertNotIn("Vestido azul", texto)
        self.assertNotIn("Kz", texto)
        self.assertEqual(texto.count("por pagar."), 6)


class TestORegistoEDono(_ComLoja):
    def test_o_processo_que_cai_a_meio_retoma_do_registo(self) -> None:
        evento = self.evento("order.created", self.encomenda)
        with (
            mock.patch.object(ad.orcamento, "avisar_o_dono", side_effect=RuntimeError("caiu")),
            self.assertRaises(RuntimeError),
        ):
            self.avisar()
        self.assertEqual(self.estado(evento), ("guardado", "por_enviar"))
        self.evento("order.created", self.encomenda, id=evento)
        self.assertEqual(self.avisar(tentativa=2), ("dono", 1))
        self.assertEqual(len(self.mensagens()), 1)

    def test_o_mesmo_evento_duas_vezes_e_um_so_aviso(self) -> None:
        evento = self.evento("order.created", self.encomenda)
        self.avisar()
        self.evento("order.created", self.encomenda, id=evento)
        self.assertEqual(self.avisar(), ("dono", 0))
        self.assertEqual(len(self.mensagens()), 1)
        self.semente.execute("SELECT count(*) FROM platform.held_notices WHERE event_id = %s", (evento,))
        self.assertEqual(self.semente.fetchone()[0], 1)

    def test_o_mesmo_evento_em_duas_sessoes_ao_mesmo_tempo_e_uma_mensagem(self) -> None:
        self.evento("order.created", self.encomenda)
        partida = threading.Barrier(2)
        desfechos: list[object] = []

        def entrega() -> None:
            partida.wait()
            try:
                desfechos.append(self.avisar(tentativa=ad.ULTIMA_ESPERA + 1))
            except Exception as erro:  # noqa: BLE001 — o ensaio confere-o em baixo
                desfechos.append(erro)

        fios = [threading.Thread(target=entrega) for _ in range(2)]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join(20)
        self.assertEqual(sorted(desfechos, key=repr), [("dono", 0), ("dono", 1)])
        self.assertEqual(len(self.mensagens()), 1)

    def test_um_aviso_que_a_saida_devolveu_leva_outra_chave(self) -> None:
        """O consumidor da resposta devolve-o a `guardado` e conta mais uma supressao."""
        evento = self.evento("order.created", self.encomenda)
        self.avisar()
        self.semente.execute(
            "UPDATE platform.held_notices SET estado = 'guardado', motivo = 'janela_fechada', "
            "supressoes = supressoes + 1 WHERE event_id = %s", (evento,),
        )
        self.assertEqual(self.volta(), 1)
        self.assertEqual(len(self.mensagens()), 2)

    def test_um_aviso_que_talvez_tenha_chegado_nunca_se_repete(self) -> None:
        """O ramo do timeout: `por_avisar` ve-se no painel e nao volta a sair."""
        evento = self.evento("order.created", self.encomenda)
        self.avisar()
        self.semente.execute(
            "UPDATE platform.held_notices SET estado = 'por_avisar', motivo = 'nao_saiu' WHERE event_id = %s",
            (evento,),
        )
        self.assertEqual(self.volta(), 0)
        self.assertEqual(len(self.mensagens()), 1)

    def test_a_mensagem_que_nao_saiu_devolve_todos_os_avisos_que_levava(self) -> None:
        """O `SQL_AVISOS_AO_DONO_POR_DAR` do `core-ts`, corrido como `kamba_app`."""
        for certeza, porque, estado in ((True, "janela_fechada", "guardado"), (False, "nao_saiu", "por_avisar")):
            with self.subTest(certeza=certeza):
                antes = self.evento("order.created", self.encomenda)
                self.avisar(tentativa=ad.ULTIMA_ESPERA + 1)
                eventos = [self.evento("order.created", self.criar_encomenda(self.tenant)) for _ in range(2)]
                self.assertEqual(self.avisar(tentativa=ad.ULTIMA_ESPERA + 1), ("dono", 2))
                self.semente.execute(
                    "SELECT reply_id::text FROM platform.agent_replies WHERE tenant_id = %s "
                    "ORDER BY criado_at DESC LIMIT 1", (self.tenant,),
                )
                valores = (self.tenant, self.semente.fetchone()[0], certeza, porque)
                app = ligacao_mod.ligar("app")
                self.addCleanup(app.close)
                with tenant_guard.tx(app, self.tenant) as cursor:
                    cursor.execute(*sql_ts(DA_RESPOSTA, "SQL_AVISOS_AO_DONO_POR_DAR", valores))
                self.assertEqual({self.estado(e) for e in eventos}, {(estado, porque)})
                self.assertEqual(self.estado(antes), ("enviado", "avisado"))
                self.semente.execute("DELETE FROM platform.held_notices WHERE tenant_id = %s", (self.tenant,))

    def test_a_outra_loja_nao_ve_os_avisos_desta(self) -> None:
        self.janela(-1)
        self.evento("order.created", self.encomenda)
        self.avisar()
        cursor = self.cursor_papel("app", self.criar_tenant())
        self.assertEqual(ad.entregar(cursor, self.tenant, self.agora, pode_esperar=False), ("dono", 0))
        self.assertEqual(self.mensagens(), [])


class TestOPainel(_ComLoja):
    """As duas leituras do painel, corridas como `kamba_app`."""

    def ler(self, nome: str, valores: tuple, tenant: str | None = None) -> list[tuple]:
        cursor = self.cursor_papel("app", tenant or self.tenant)
        cursor.execute(*sql_ts(DO_PAINEL, nome, valores))
        return [tuple(linha) for linha in cursor.fetchall()]

    def do_estado(self, estado: str, tenant: str | None = None) -> list[tuple]:
        return self.ler("SQL_AVISOS_AO_DONO", (tenant or self.tenant, estado, 7, 10, 20), tenant)

    def test_o_que_espera_pelo_dono_ve_se_com_o_numero_da_encomenda(self) -> None:
        self.janela(-1)
        self.evento("order.created", self.encomenda)
        self.assertEqual(self.do_estado("guardado"), [], "ainda a juntar-se aos seguintes")
        self.avisar()
        [linha] = self.do_estado("guardado")
        self.assertEqual(
            (linha[0], linha[2], linha[5]), ("order.created", "janela_fechada", self.numero(self.encomenda))
        )
        self.assertEqual(self.do_estado("guardado", self.criar_tenant()), [])
        self.janela(24)
        self.volta()
        self.assertEqual(self.do_estado("guardado"), [])

    def test_o_que_ficou_por_enviar_num_processo_que_morreu_ve_se(self) -> None:
        self.evento("order.created", self.encomenda, ha_s=11 * 60)
        self.assertEqual([x[2] for x in self.do_estado("guardado")], ["por_enviar"])

    def test_o_incerto_ve_se_durante_sete_dias(self) -> None:
        evento = self.evento("order.created", self.encomenda)
        for dias, vistos in ((6, 1), (8, 0)):
            self.semente.execute(
                "UPDATE platform.held_notices SET estado = 'por_avisar', motivo = 'nao_saiu', "
                "mudado_at = now() - make_interval(days => %s) WHERE event_id = %s", (dias, evento),
            )
            self.assertEqual(len(self.do_estado("por_avisar")), vistos)

    def test_a_falta_do_contacto_do_dono(self) -> None:
        self.assertEqual(self.ler("SQL_HA_DONO", (self.tenant,)), [(True,)])
        self.semente.execute(
            "UPDATE platform.contacts SET papel = 'cliente' WHERE contact_id = %s", (self.dono,)
        )
        self.assertEqual(self.ler("SQL_HA_DONO", (self.tenant,)), [(False,)])


class TestOQueJaNaoSeDiz(_ComLoja):
    def test_o_dono_que_confirmou_o_pagamento_nao_recebe_aviso_dele(self) -> None:
        for actor, esperado in ((self.dono, ("calado", "dono_ja_sabe")), (self.segundo, ("enviado", "avisado"))):
            with self.subTest(dono=actor == self.dono):
                self.semente.execute(
                    "DELETE FROM platform.manual_confirmations WHERE tenant_id = %s", (self.tenant,)
                )
                self.semente.execute(
                    "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, "
                    " actor_contact_id, canal_msg_id, valor_declarado_minor, valor_bate, decisao) "
                    "VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, 'confirma')",
                    (self.tenant, self.cobranca, actor, f"msg-{uuid.uuid4().hex}", VALOR),
                )
                evento = self.evento(
                    "payment.manual_confirmed", self.encomenda,
                    {"order_id": self.encomenda, "valor_minor": VALOR},
                )
                self.avisar(tentativa=ad.ULTIMA_ESPERA + 1)
                self.assertEqual(self.estado(evento), esperado)

    def test_o_artigo_reposto_cala_se(self) -> None:
        self.artigo("VESTIDO-AZUL", stock=ad.STOCK_BAIXO_LIMIAR)
        evento = self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 4})
        self.assertEqual(self.avisar(), ("dono", 0))
        self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_JA_NAO_E))
        self.assertEqual(self.mensagens(), [])

    def test_dois_avisos_do_mesmo_artigo_sao_um(self) -> None:
        self.artigo("VESTIDO-AZUL", stock=0)
        velho = self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 4}, ha_s=10)
        novo = self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 0})
        self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(self.estado(velho), ("calado", g.MOTIVO_SUBSTITUIDO))
        self.assertEqual(self.estado(novo)[0], "enviado")

    def test_o_stock_sem_arquivo_espera_e_depois_desiste(self) -> None:
        evento = self.evento("stock.low")
        with self.assertRaises(Adiar) as espera:
            self.avisar()
        self.assertEqual(espera.exception.segundos, ad.ESPERA_DO_ARQUIVO_S)
        self.assertEqual(self.avisar(tentativa=ad.ULTIMA_ESPERA + 1), ("dono_pendente", 1))
        self.assertEqual(self.estado(evento), ("guardado", "por_enviar"))
        self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)
        self.avisar()
        self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_SEM_ARQUIVO))


class TestONomeDecidido(_ComLoja):
    """KAM-503. O dono sabe o que uma pessoa decidiu do nome, e o que fazer a seguir."""

    def decidir(self, sku: str, nome: str, decisao: str, origem: str = "humano") -> None:
        self.semente.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "versao_politica, origem, conteudo_sha256) VALUES (%s, 'produto', %s, %s, '{x}', '1.0.0+ensaio', %s, "
            "platform.conteudo_sha256_do_produto('casa', %s))", (self.tenant, sku, decisao, origem, nome))

    def produto(self, sku: str, decisao: str, nome: str = "Faca de mato") -> str:
        self.semente.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "versao_politica, origem, conteudo_sha256) VALUES (%s, 'categoria', 'casa', 'permitida', '{}', "
            "'1.0.0+ensaio', 'regra', sha256('x'))", (self.tenant,))
        self.artigo(sku, stock=5, nome=nome)
        self.semente.execute("UPDATE platform.offer_terms SET estado = 'rascunho' WHERE tenant_id = %s", (self.tenant,))
        self.decidir(sku, nome, "condicional", "llm")
        self.decidir(sku, nome, decisao)
        return self.evento(ad.NOME_REVISTO, payload={"sku": sku, "decisao": decisao})

    def test_cada_desfecho_diz_o_que_fazer(self) -> None:
        for sku, decisao, chave in (("A", "permitida", "nome_aprovado"), ("B", "bloqueada", "nome_recusado")):
            with self.subTest(decisao=decisao):
                evento = self.produto(sku, decisao)
                self.assertEqual(self.avisar(), ("dono", 1))
                self.assertEqual(self.estado(evento)[0], "enviado")
                self.assertEqual(self.mensagens()[-1], ad.TEXTOS_AO_DONO[chave].format(nome="Faca de mato"))
                self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)

    def test_o_produto_que_nasceu_no_whatsapp_leva_a_referencia(self) -> None:
        ingestao = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.catalog_ingestions (id, tenant_id, media_ref, media_id_meta, sku, estado, "
            "categoria_restrita, extraido) VALUES (%s, %s, %s, 'm1', 'A', 'bloqueada_categoria', 'revisao_pendente', "
            "'{\"nome\": {\"valor\": \"Faca de mato\"}}')", (ingestao, self.tenant, f"t/{self.tenant}/catalogo/2026/12/{uuid.uuid4()}"))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.catalog_ingestions WHERE id = %s", (ingestao,))
        self.produto("A", "permitida")
        self.avisar()
        self.assertEqual(self.mensagens(), [ad.TEXTOS_AO_DONO["nome_aprovado_aqui"].format(
            nome="Faca de mato", referencia=ad.referencia_do_produto(ingestao))])

    def test_sem_resumo_por_confirmar_nao_se_manda_carregar_um_ficheiro_que_nao_ha(self) -> None:
        ingestao = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.catalog_ingestions (id, tenant_id, media_ref, media_id_meta, sku, estado) "
            "VALUES (%s, %s, %s, 'm1', 'A', 'descartada')",
            (ingestao, self.tenant, f"t/{self.tenant}/catalogo/2026/12/{uuid.uuid4()}"))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.catalog_ingestions WHERE id = %s", (ingestao,))
        self.produto("A", "permitida")
        self.avisar()
        self.assertEqual(self.mensagens(), [ad.TEXTOS_AO_DONO["nome_aprovado_a_mao"].format(nome="Faca de mato")])

    def test_um_nome_novo_que_so_o_motor_aceitou_nao_se_diz_aprovado_por_uma_pessoa(self) -> None:
        evento = self.produto("A", "bloqueada")
        self.semente.execute("UPDATE platform.offer_terms SET nome = 'Canivete' WHERE tenant_id = %s", (self.tenant,))
        self.decidir("A", "Canivete", "permitida", "llm")
        self.assertEqual(self.avisar(), ("dono", 0))
        self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_JA_NAO_E))

    def test_o_nome_que_o_dono_mudou_e_o_que_ja_esta_a_venda_calam_se(self) -> None:
        for sku, mudanca in (("A", "nome = 'Canivete'"), ("B", "estado = 'publicado'"), ("C", "deleted_at = now()")):
            with self.subTest(mudanca=mudanca):
                evento = self.produto(sku, "permitida")
                self.semente.execute(
                    f"UPDATE platform.offer_terms SET {mudanca} WHERE tenant_id = %s AND sku = %s", (self.tenant, sku))
                self.assertEqual(self.avisar(), ("dono", 0))
                self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_JA_NAO_E))
        self.assertEqual(self.mensagens(), [])


class TestALimitacao(_ComLoja):
    """KAM-529. O dono sabe que a loja ficou limitada, e o que uma pessoa decidiu do recurso."""

    #: Como a loja esta quando o aviso sai: o que a `loja_limitacao` devolve.
    ESTADOS = {"avisada": None, "levantada": None, "aplicada": (True, "por_pedir"), "decidida": (False, "por_pedir"),
               "mantida": (True, "mantido")}

    def loja(self, mudanca: str):
        linha = self.ESTADOS[mudanca]
        valores = "false" if linha is None else "true"
        automatica, recurso = linha or (True, "")
        return mock.patch.object(ad, "SQL_LIMITACAO", f"SELECT {automatica}, '{recurso}' WHERE {valores}")

    def test_cada_mudanca_tem_o_seu_texto_e_nenhum_diz_o_que_a_regra_mediu(self) -> None:
        for mudanca in ("avisada", "aplicada", "decidida", "mantida", "levantada"):
            with self.subTest(mudanca=mudanca):
                evento = self.evento(ad.LIMITACAO, payload={"mudanca": mudanca})
                with self.loja(mudanca):
                    self.assertEqual(self.avisar(), ("dono", 1))
                self.assertEqual(self.estado(evento)[0], "enviado")
                texto = self.mensagens()[-1]
                self.assertEqual(texto, ad.TEXTOS_AO_DONO[f"limitacao_{mudanca}"])
                self.assertNotRegex(texto.lower(), r"entreg|risco|sinal|peso|fraude")
                self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)

    def test_o_aviso_diz_quantas_vendas_antigas_estao_por_marcar(self) -> None:
        cursor = mock.Mock()
        aviso = mock.Mock(event_id="e")
        for n, dito in ((0, ""), (1, " Tem um pedido antigo,"), (4, " Tem 4 pedidos antigos, já pagos,")):
            cursor.fetchone.return_value = (n,)
            with (mock.patch.object(ad, "_payload", return_value={"mudanca": "avisada"}),
                  mock.patch.object(ad, "_limitacao_em_vigor", return_value=("levantada", "avisada"))):
                [(texto, _)], _calados = ad._da_limitacao(cursor, self.tenant, [aviso], self.agora, pode_esperar=False)
            self.assertTrue(texto.startswith(ad.TEXTOS_AO_DONO["limitacao_avisada"] + dito), texto)

    def test_a_conta_das_vendas_por_marcar_e_so_das_pagas_ha_mais_de_sete_dias(self) -> None:
        def contar(dias: int) -> int:
            self.semente.execute(ad.SQL_POR_MARCAR, (self.tenant, self.agora + datetime.timedelta(days=dias)))
            return self.semente.fetchone()[0]

        self.assertEqual(contar(30), 0, "por pagar")
        self.semente.execute("BEGIN")
        self.addCleanup(self.semente.execute, "ROLLBACK")
        for estado in ("aguarda_pagamento", "paga"):
            self.semente.execute(
                "UPDATE platform.orders_mirror SET estado = %s, version = version + 1, paga_at = %s, "
                "paga_via = 'provider_autenticado', expira_at = now() + interval '1 day' WHERE id = %s",
                (estado, self.agora if estado == "paga" else None, self.encomenda))
        self.assertEqual((contar(6), contar(8)), (0, 1))

    def test_diz_se_como_a_loja_esta_e_nao_a_ultima_que_chegou(self) -> None:
        # A fila entrega-as em qualquer ordem: registada por ultimo, a `avisada` dizia «Nada mudou» a uma limitada.
        for certa, outra in (("aplicada", "avisada"), ("levantada", "aplicada"), ("levantada", "avisada"),
                             ("mantida", "aplicada")):
            with self.subTest(certa=certa, outra=outra):
                primeira = self.evento(ad.LIMITACAO, payload={"mudanca": certa}, ha_s=60)
                segunda = self.evento(ad.LIMITACAO, payload={"mudanca": outra})
                with self.loja(certa):
                    self.assertEqual(self.avisar(), ("dono", 1))
                self.assertEqual(self.mensagens()[-1], ad.TEXTOS_AO_DONO[f"limitacao_{certa}"])
                self.assertEqual(self.estado(segunda), ("calado", g.MOTIVO_SUBSTITUIDO))
                self.assertEqual(self.estado(primeira)[0], "enviado")
                self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)

    def test_a_que_ja_nao_e_verdade_nao_se_diz(self) -> None:
        evento = self.evento(ad.LIMITACAO, payload={"mudanca": "levantada"})
        with self.loja("aplicada"):
            self.avisar()
        self.assertEqual((self.mensagens(), self.estado(evento)), ([], ("calado", g.MOTIVO_SUBSTITUIDO)))

    def test_o_agr_le_a_limitacao_com_o_papel_dele(self) -> None:
        conexao = ligacao_mod.ligar("app")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        self.assertEqual(ad._limitacao_em_vigor(cursor), ("levantada", "avisada"))

    def test_sem_arquivo_espera_e_depois_desiste(self) -> None:
        evento = self.evento(ad.LIMITACAO)
        with self.assertRaises(Adiar) as espera:
            self.avisar()
        self.assertEqual(espera.exception.segundos, ad.ESPERA_DO_ARQUIVO_S)
        self.assertEqual(self.avisar(tentativa=ad.ULTIMA_ESPERA + 1), ("dono_pendente", 1))
        self.assertEqual(self.estado(evento), ("guardado", "por_enviar"))
        self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)
        self.avisar()
        self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_SEM_ARQUIVO))


class TestSemAtendimento(_ComLoja):
    """KAM-447. Um cliente pediu uma pessoa, e a loja nao tem o atendimento configurado."""

    def passagem(self, status: str = "degraded", externo: str | None = None, ha_dias: int = 0, conversa: str | None = None) -> None:
        self.semente.execute(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo, external_id, opened_at) "
            "VALUES (%s, %s, %s, %s, 'falar_com_a_loja', %s, %s)",
            (str(uuid.uuid4()), self.tenant, conversa or self.conversa_do_cliente, status, externo,
             self.agora - datetime.timedelta(days=ha_dias)))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.handoffs WHERE tenant_id = %s", (self.tenant,))

    def test_o_dono_sabe_quantos_clientes_nao_chegaram_a_ninguem_numa_so_mensagem(self) -> None:
        primeiro = self.evento(ad.SEM_ATENDIMENTO, payload={"conversation_id": self.conversa_do_cliente})
        self.passagem()
        # O mesmo cliente outra vez, e um pedido cujo prazo acabou sem ninguem, contam uma conversa.
        self.passagem("timeout")
        # Uma passagem que degradou por outra razao nao e falta de configuracao: nao traz este aviso.
        self.passagem(conversa=self.conversa(factories.contacto(self.semente, self.tenant)))
        self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(self.mensagens()[-1], ad.TEXTOS_AO_DONO["sem_atendimento_um"])
        self.agora += datetime.timedelta(seconds=ad.PERIODO_S + 1)
        outra = self.conversa(factories.contacto(self.semente, self.tenant))
        self.passagem("timeout", conversa=outra)
        segundo, terceiro = (
            self.evento(ad.SEM_ATENDIMENTO, payload={"conversation_id": c}) for c in (outra, self.conversa_do_cliente)
        )
        self.assertEqual(self.avisar(), ("dono", 2))
        self.assertEqual(self.mensagens()[-1], ad.TEXTOS_AO_DONO["sem_atendimento"].format(n=2))
        for evento in (primeiro, segundo, terceiro):
            self.assertEqual(self.estado(evento)[0], "enviado")

    def test_o_que_ja_se_abriu_o_que_o_cliente_deixou_e_o_antigo_calam_se(self) -> None:
        for nome, passagem in (("aberta", {"externo": "cw-1"}), ("cancelada", {"status": "cancelled"}), ("antiga", {"ha_dias": 8})):
            with self.subTest(nome):
                self.passagem(**passagem)
                evento = self.evento(ad.SEM_ATENDIMENTO, payload={"conversation_id": self.conversa_do_cliente})
                self.assertEqual(self.avisar(), ("dono", 0))
                self.assertEqual(self.estado(evento), ("calado", g.MOTIVO_JA_NAO_E))
        self.assertEqual(self.mensagens(), [])


class TestONumero(_ComLoja):
    """KAM-441. A Meta mexeu no numero da loja, e o dono le como ele esta agora."""

    AVISO = {"activo": True, "em": "2026-12-27T09:00:00Z", "ate": "2027-01-05T13:00:00Z", "motivo": "account_restriction"}

    def pnid(self) -> str:
        self.semente.execute("SELECT phone_number_id FROM platform.tenant_channels WHERE id = %s", (self.canal,))
        return self.semente.fetchone()[0]

    def canal_com(self, estado: str, motivo: str | None = None, **avisos) -> None:
        self.semente.execute(
            "UPDATE platform.tenant_channels SET estado = %s, motivo_restricao = %s, avisos_meta = %s::jsonb WHERE id = %s",
            (estado, motivo, json.dumps(avisos), self.canal),
        )

    def mudou(self, **kw) -> str:
        return self.evento(ad.NUMERO, payload={"phone_number_id": self.pnid()}, **kw)

    def test_a_restricao_leva_a_hora_de_luanda(self) -> None:
        self.canal_com("restrito", "policy", iniciar_conversas=self.AVISO)
        self.agora = datetime.datetime(2026, 12, 27, 12, tzinfo=datetime.UTC)
        self.semente.execute("SELECT 1")
        evento = self.mudou()
        self.semente.execute("UPDATE platform.held_notices SET criado_at = %s WHERE event_id = %s", (self.agora, evento))
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = %s, window_expires_at = %s WHERE id = %s",
            (self.agora, self.agora + datetime.timedelta(days=30), self.conversa_do_dono),
        )
        self.assertEqual(self.avisar(), ("dono", 1))
        [texto] = self.mensagens()
        self.assertIn("começar conversas até 05/01/2027 às 14:00.", texto)
        self.assertEqual(self.estado(evento)[0], "enviado")

    def test_dois_avisos_do_mesmo_numero_sao_uma_mensagem_com_o_estado_de_agora(self) -> None:
        primeiro = self.mudou(ha_s=60)
        segundo = self.mudou()
        self.canal_com("ativo")
        self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(len(self.mensagens()), 1)
        self.assertIn("a funcionar sem limitações", self.mensagens()[0])
        self.assertEqual({self.estado(primeiro)[0], self.estado(segundo)[0]}, {"enviado", "calado"})

    def test_de_um_canal_que_a_kamba_suspendeu_nao_se_fala_aqui(self) -> None:
        self.canal_com("suspenso")
        evento = self.mudou()
        self.avisar()
        self.assertEqual((self.mensagens(), self.estado(evento)), ([], ("calado", g.MOTIVO_JA_NAO_E)))

    def test_o_da_outra_loja_nao_se_le(self) -> None:
        self.canal_com("ativo")
        evento = self.evento(ad.NUMERO, payload={"phone_number_id": "de-outra-loja"})
        self.avisar()
        self.assertEqual((self.mensagens(), self.estado(evento)[0]), ([], "calado"))


class TestOCancelamento(_ComLoja):
    """KAM-399. O que a loja ouve quando o cliente cancela, ou pede para cancelar uma paga."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar_cancelamento)
        self.valor = ad.kz_display(VALOR)

    def _limpar_cancelamento(self) -> None:
        for tabela in ("refund_decisions", "refund_cases", "order_corrections", "order_cancel_requests",
                       "order_missing_items", "order_preparations"):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    def em(self, estado: str):
        return mock.patch.object(
            ad, "_ler_encomendas",
            lambda *_: {self.encomenda: ad._Encomenda("ES000001", estado, VALOR, ())},
        )

    def preparacao(self, estado: str) -> None:
        """A preparacao no `estado`, pelos passos que o gatilho deixa. So se prepara o que se paga em numerario."""
        self.semente.execute(
            "WITH e AS (UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', "
            "             meio_pagamento = 'numerario_loja', version = version + 1 "
            "            WHERE id = %s AND estado = 'criada' RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log "
            "       (tenant_id, order_id, de, para, version, causa, actor_kind, actor_id) "
            "SELECT tenant_id, id, 'criada', 'aguarda_pagamento', version, 'charge.issued', 'ops', 'ops-1' FROM e",
            (self.encomenda,),
        )
        self.semente.execute(
            "INSERT INTO platform.order_preparations (tenant_id, order_id, estado, prazo_at, causa, actor_kind, "
            " actor_id) VALUES (%s, %s, 'em_preparacao', now(), 'loja', 'dono', 'dono-1') "
            "ON CONFLICT (tenant_id, order_id) DO NOTHING", (self.tenant, self.encomenda),
        )
        if estado != "em_preparacao":
            self.semente.execute(
                "UPDATE platform.order_preparations SET estado = %s, version = version + 1 WHERE order_id = %s",
                (estado, self.encomenda),
            )

    def pedido(self, decisao: str | None = None, por: str | None = None) -> None:
        self.semente.execute(
            "INSERT INTO platform.order_cancel_requests (id, tenant_id, order_id, decisao, decidido_por, "
            " decidido_at) VALUES (%s, %s, %s, %s, %s, CASE WHEN %s::text IS NULL THEN NULL ELSE now() END)",
            (str(uuid.uuid4()), self.tenant, self.encomenda, decisao, por, decisao),
        )

    def test_a_cancelada_diz_em_que_ponto_estava_e_o_que_fazer(self) -> None:
        for estado, ponto in (
            (None, "Ainda não estava em preparação."),
            ("em_preparacao", "Estava em preparação: não continue, e arrume os artigos."),
            ("em_conferencia", "Estava em preparação: não continue, e arrume os artigos."),
            ("pronta", "Já estava pronto: arrume os artigos."),
        ):
            with self.subTest(estado):
                if estado:
                    self.preparacao(estado)
                evento = self.evento("order.cancelled", self.encomenda)
                with self.em("cancelada"):
                    self.assertEqual(self.avisar(), ("dono", 1), "um cancelamento nao espera pelos seguintes")
                self.assertEqual(
                    self.mensagens()[-1],
                    f"O cliente cancelou o pedido ES000001, que ainda não estava pago. {ponto}",
                )
                self.assertEqual(self.estado(evento), ("enviado", "avisado"))

    def test_a_que_acabou_de_entrar_diz_so_que_foi_cancelada(self) -> None:
        nova = self.evento("order.created", self.encomenda)
        self.evento("order.cancelled", self.encomenda)
        with self.em("cancelada"):
            self.assertEqual(self.avisar(), ("dono", 2))
        [texto] = self.mensagens()
        self.assertIn("O cliente cancelou o pedido ES000001", texto)
        self.assertNotIn("entrou", texto)
        self.assertEqual(self.estado(nova)[0], "enviado")

    def test_o_pagamento_que_chega_depois_nao_apaga_o_aviso(self) -> None:
        self.preparacao("em_preparacao")
        self.evento("order.cancelled", self.encomenda)
        self.evento("payment.confirmed", self.encomenda, {"order_id": self.encomenda, "valor_minor": VALOR})
        with self.em("cancelada"):
            self.assertEqual(self.avisar(), ("dono", 2))
        [texto] = self.mensagens()
        self.assertIn("não continue, e arrume os artigos", texto)
        self.assertIn("Atenção: o pedido foi cancelado.", texto)

    def test_o_pedido_de_uma_paga_leva_o_valor_e_diz_onde_se_decide(self) -> None:
        self.preparacao("em_preparacao")
        self.pedido()
        self.evento("order.exception", self.encomenda)
        with self.em("paga"):
            self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(
            self.mensagens(),
            [
                f"O cliente quer cancelar o pedido ES000001, já pago: {self.valor}. Está em "
                "preparação. Aceite ou recuse no painel da loja."
            ],
        )

    def test_o_pedido_que_a_loja_ja_decidiu_cala_se(self) -> None:
        for decisao, estado in (("aceite", "reembolso_pendente"), ("recusado", "paga")):
            with self.subTest(decisao):
                self.pedido(decisao, "dono:1")
                evento = self.evento("order.exception", self.encomenda)
                with self.em(estado):
                    self.avisar()
                self.assertEqual(self.estado(evento), ("calado", "ja_nao_e_verdade"))
                self.semente.execute(
                    "DELETE FROM platform.order_cancel_requests WHERE tenant_id = %s", (self.tenant,)
                )
        self.assertEqual(self.mensagens(), [])

    def test_a_paga_fora_do_prazo_sem_stock_chega_ao_dono(self) -> None:
        """KAM-554. Tambem a quem confirmou o pagamento: o que nao sabe e que ficou sem os artigos."""
        ler = ad._ler_encomendas
        with mock.patch.object(ad, "_ler_encomendas", lambda *a: {
            i: dataclasses.replace(e, estado="paga") for i, e in ler(*a).items()}):
            sem_ela = self.evento("order.exception", self.encomenda)
            self.avisar()
            self.assertEqual((self.mensagens(), self.estado(sem_ela)[0]), ([], "calado"))
            self.semente.execute(
                "UPDATE platform.orders_mirror SET excepcao = 'pagamento_tardio_sem_stock' WHERE id = %s", (self.encomenda,))
            self.semente.execute(
                "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
                " valor_declarado_minor, valor_bate, decisao) "
                "VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, 'confirma')",
                (self.tenant, self.cobranca, self.dono, f"msg-{uuid.uuid4().hex}", VALOR))
            dele = self.evento("payment.manual_confirmed", self.encomenda, {"order_id": self.encomenda, "valor_minor": VALOR})
            aviso = self.evento("order.exception", self.encomenda)
            self.assertEqual(self.avisar(), ("dono", 1), "nao espera pelos seguintes")
            self.assertEqual(self.estado(dele), ("calado", "dono_ja_sabe"))
            [texto] = self.mensagens()
            self.assertIn("chegou depois do prazo, e já não há stock que chegue para ele", texto)
            self.assertEqual(self.estado(aviso), ("enviado", "avisado"))
            # O cliente pede para cancelar: a loja decide a saber que nao tem os artigos.
            self.pedido()
            self.evento("order.exception", self.encomenda)
            self.avisar()
            self.assertIn("quer cancelar", self.mensagens()[-1])
            self.assertIn("já não há stock", self.mensagens()[-1])
            # Recusou, e ja tinha comecado antes de o prazo acabar: continua a precisar de o saber.
            self._limpar_cancelamento()
            self.pedido("recusado", "dono")
            self.preparacao("em_preparacao")
            self.evento("order.exception", self.encomenda)
            self.avisar()
            self.assertEqual(self.mensagens()[-1], texto)
            self.preparacao("pronta")
            depois = self.evento("order.exception", self.encomenda)
            self.avisar()
            self.assertEqual((len(self.mensagens()), self.estado(depois)[0]), (3, "calado"))

    def test_a_cancelada_pela_regra_diz_quanto_falta_devolver(self) -> None:
        self.preparacao("pronta")
        self.pedido("aceite", ad.PELA_REGRA)
        self.evento("order.exception", self.encomenda)
        with self.em("reembolso_pendente"):
            self.assertEqual(self.avisar(), ("dono", 1))
        [texto] = self.mensagens()
        self.assertIn("como definiu para a sua loja", texto)
        self.assertIn("arrume os artigos", texto)
        # As unidades de uma paga ja sairam do stock, e nada as repoe sozinho.
        self.assertIn("Reponha a quantidade dos artigos na página dos produtos", texto)
        self.assertIn(f"Falta devolver {self.valor}.", texto)
        self.assertNotIn("Já devolveu", texto)

    def test_a_cancelada_pela_regra_desconta_o_que_ja_se_devolveu(self) -> None:
        self.preparacao("em_preparacao")
        self.pedido("aceite", ad.PELA_REGRA)
        self.semente.execute(
            "INSERT INTO platform.order_missing_items (id, tenant_id, order_id, linhas, valor_minor, resolucao, "
            " resolvida_at, resolvida_por, devolvida_at, devolvida_por, actor_kind, actor_id, escolha, "
            " escolhida_at) "
            "VALUES (%s, %s, %s, '[{\"sku\": \"CINTO\", \"qty\": 1}]'::jsonb, 25000, 'seguir_sem_ele', now(), 'cliente', "
            " now(), 'dono:1', 'dono', '1', 'seguir_sem_ele', now())",
            (str(uuid.uuid4()), self.tenant, self.encomenda),
        )
        # KAM-411: das partes que a loja quis devolver ao corrigi-la, so nao conta a que foi engano.
        for valor, desfecho in ((8000, "reembolsado"), (2000, "credito"), (7000, None), (4000, "engano")):
            self.semente.execute(
                "WITH k AS (INSERT INTO platform.order_corrections "
                "  (tenant_id, order_id, tipo, motivo, estado, valor_minor, currency, pedido_evento_id, actor_kind, actor_id) "
                "  VALUES (%s, %s, 'reembolso_parcial', 'outro', 'pedida', %s, 'AOA', gen_random_uuid(), 'dono', '1') "
                "  RETURNING tenant_id, order_id, valor_minor, pedido_evento_id) "
                "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
                "SELECT tenant_id, order_id, 'correccao_da_loja', valor_minor, 'aberto', pedido_evento_id FROM k RETURNING id",
                (self.tenant, self.encomenda, valor),
            )
            [caso] = self.semente.fetchone()
            if desfecho is not None:
                self.semente.execute(
                    "INSERT INTO platform.refund_decisions (tenant_id, refund_case_id, desfecho, prova_ref, actor_type, actor_id) "
                    "VALUES (%s, %s, %s, %s, 'owner', %s)",
                    (self.tenant, caso, desfecho, "TRF1" if desfecho == "reembolsado" else None, self.tenant))
        self.evento("order.exception", self.encomenda)
        with self.em("reembolso_pendente"):
            self.avisar()
        [texto] = self.mensagens()
        self.assertIn(f"Já devolveu, ou tem por devolver, {ad.kz_display(42000)} deste pedido: desconte-os.", texto)

    def test_o_pedido_de_uma_que_ja_saiu_nao_diz_aceite(self) -> None:
        self.pedido()
        self.evento("order.exception", self.encomenda)
        with self.em("entregue"):
            self.avisar()
        [texto] = self.mensagens()
        self.assertIn("já foi entregue", texto)
        self.assertNotIn("Aceite", texto)


class TestARevisao(_ComLoja):
    """Os achados da revisao adversarial, um a um."""

    def por_estado(self, estado: str):
        return mock.patch.object(
            ad, "_ler_encomendas",
            lambda *_: {self.encomenda: ad._Encomenda("ES000001", estado, VALOR, ())},
        )

    def pagou(self, tipo: str = "payment.confirmed") -> str:
        return self.evento(tipo, self.encomenda, {"order_id": self.encomenda, "valor_minor": VALOR})

    def test_o_pagamento_de_uma_encomenda_caida_diz_se(self) -> None:
        pago = f"Pagamento confirmado do pedido ES000001: {ad.kz_display(VALOR)}."
        for estado, porque in ad.CAIDAS.items():
            for nova in (False, True):
                with self.subTest(estado=estado, nova=nova):
                    if nova:
                        self.evento("order.created", self.encomenda)
                    self.pagou()
                    with self.por_estado(estado):
                        self.avisar(tentativa=ad.ULTIMA_ESPERA + 1)
                    texto = self.mensagens()[-1]
                    self.assertIn(pago, texto)
                    self.assertIn(f"Atenção: o pedido {porque}.", texto)
                    self.assertEqual("entrou, mas entretanto" in texto, nova)
                    self.assertNotIn("Já está pago.", texto)

    def test_o_pagamento_do_fornecedor_sai_mesmo_com_outro_confirmado_pelo_dono(self) -> None:
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, "
            " actor_contact_id, canal_msg_id, valor_declarado_minor, valor_bate, decisao) "
            "VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, 'confirma')",
            (self.tenant, self.cobranca, self.dono, f"msg-{uuid.uuid4().hex}", VALOR),
        )
        dele, outro = self.pagou("payment.manual_confirmed"), self.pagou()
        self.assertEqual(self.avisar(), ("dono", 1))
        self.assertEqual(self.estado(dele), ("calado", "dono_ja_sabe"))
        self.assertEqual(self.estado(outro), ("enviado", "avisado"))

    def test_dois_pagamentos_da_encomenda_nova_dizem_se_os_dois(self) -> None:
        self.evento("order.created", self.encomenda)
        self.pagou()
        self.pagou()
        self.assertEqual(self.avisar(), ("dono", 3))
        self.assertEqual(self.mensagens()[0].count("Pagamento confirmado"), 2)

    def test_o_que_nao_cabe_na_mensagem_continua_por_dar(self) -> None:
        self.artigo("VESTIDO-AZUL", stock=1)
        self.evento("order.created", self.encomenda, ha_s=5)
        stock = self.evento("stock.low", payload={"sku": "VESTIDO-AZUL", "stock": 1})
        with mock.patch.object(ad, "TECTO_DA_MENSAGEM", 130):
            self.assertEqual(self.avisar(), ("dono", 1))
        self.assertIn("E mais 1. Veja tudo no painel da loja.", self.mensagens()[0])
        self.assertEqual(self.estado(stock)[0], "guardado")
        self.assertEqual(self.volta(), 1)
        self.assertEqual(self.mensagens()[-1], "Stock baixo: Vestido azul. Disponível: 1.")

    def test_os_que_a_leitura_nao_trouxe_contam_se(self) -> None:
        for _ in range(3):
            encomenda = self.criar_encomenda(self.tenant)
            self.linhas(encomenda, LINHAS)
            self.evento("order.created", encomenda)
        with mock.patch.object(ad, "TECTO_DE_AVISOS", 2):
            self.assertEqual(self.avisar(), ("dono", 2))
        [texto] = self.mensagens()
        self.assertTrue(texto.startswith("Tem 3 avisos da sua loja."), texto)
        self.assertTrue(texto.endswith("E mais 1. Veja tudo no painel da loja."), texto)

    def test_um_evento_ja_consumido_que_volta_nao_grava_aviso(self) -> None:
        evento = str(uuid.uuid4())
        self.arquivar(evento, "order.created", {"order_id": self.encomenda})
        self.semente.execute(self.ja_passadas())
        self.addCleanup(
            self.semente.execute, "DELETE FROM platform.events_consumed WHERE event_id = %s", (evento,)
        )
        self.evento("order.created", self.encomenda, id=evento)
        self.semente.execute("SELECT count(*) FROM platform.held_notices WHERE event_id = %s", (evento,))
        self.assertEqual(self.semente.fetchone()[0], 0)

    @staticmethod
    def ja_passadas() -> str:
        """A instrucao da migracao que marca as encomendas ja existentes."""
        [ficheiro] = (RAIZ / "db/migrations/versions").glob("*_avisos_ao_dono.py")
        return re.search(r'SQL_JA_PASSADAS = """(.*?)"""', ficheiro.read_text(encoding="utf-8"), re.S)[1]
