"""KAM-440: a encomenda que ficou sem resposta esclarece-se, e nunca ha duas.

O turno corre no grafo inteiro, e a verificacao pelo consumidor real com a base em duplo. O COM e um
duplo que responde a `/internal/order-by-intent` pelas quatro partes da chave; o do outro lado mede-se em
`services/com/tests/orders.saga.test.ts`, e o SQL em `db/tests_agr/test_encomenda_incerta.py`.
"""

from __future__ import annotations

import hashlib
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest import mock

import test_com
from kamba_agr.encomenda_incerta import (
    ROTA,
    SQL_EMITIR_INCERTA,
    TIPO_DA_INCERTA,
    EncomendasIncertas,
    IncertaPorLer,
    tentativa_id,
)
from kamba_agr.eventos import guardados as g
from kamba_agr.eventos import incertas as i
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.tls.com import CABECALHO_TENANT, RespostaDoCom
from kamba_agr.handoff.portas import HandoffIndisponivel
from kamba_agr.verticais.vendedor.textos import (
    TEXTOS_DA_INCERTA,
    TEXTOS_DO_CANCELAMENTO,
    TEXTOS_DO_CARRINHO,
)
from test_avisos_guardados import ComGuardados
from test_carrinho_de_varias_linhas import ARROZ, CAMISA, ComDaLoja, ComVariasLinhas, _loja
from test_eventos import CONTACTO, CONVERSA, TENANT, envelope_cru
from test_referencia_ao_cliente import monta

NUMERO = "K7H3Q1"
CHAVE = "ab" * 32
EM_BAIXO = (503, "UPSTREAM_TIMEOUT")


class ComComConsulta(ComDaLoja):
    """O COM que cai antes ou depois de escrever, e sabe dizer o que escreveu."""

    #: Quantas respostas do `create-order` se perdem depois de a encomenda existir.
    perder = 0

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota == ROTA and not self.avarias.get(rota):
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            chave = (cabecalhos[CABECALHO_TENANT], corpo["contact_id"], corpo["draft_id"], corpo["draft_version"])
            criada = self.encomendas.get(chave)
            valor = {"situacao": "inexistente", "intent_key": CHAVE}
            if criada:
                valor.update(situacao="criada", order_id=criada, numero_publico=NUMERO, estado="criada")
            return RespostaDoCom(200, {"tipo": "ok", "valor": valor})
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if rota == "/internal/create-order" and resposta.estado == 200 and self.perder:
            self.perder -= 1
            return RespostaDoCom(EM_BAIXO[0], {"tipo": "erro", "erro": EM_BAIXO[1]})
        return resposta

    def quantas(self, rota: str) -> int:
        return sum(p["rota"] == rota for p in self.pedidos)


class _Eventos:
    """A ligacao em que o AGR emite. Guarda o que se emitiu; `erro` e a base em baixo."""

    def __init__(self) -> None:
        self.emitidos: list[tuple] = []
        self.erro: Exception | None = None

    def abrir(self) -> "_Eventos":
        return self

    cursor = abrir

    def execute(self, sql: str, parametros: tuple = ()) -> None:
        if sql == SQL_EMITIR_INCERTA:
            if self.erro is not None:
                raise self.erro
            self.emitidos.append(parametros)

    def fetchone(self) -> tuple:
        return (test_com.TENANT,)

    def commit(self) -> None: ...

    def rollback(self) -> None: ...

    def close(self) -> None: ...

    def __enter__(self) -> "_Eventos":
        return self

    def __exit__(self, *_: Any) -> None: ...


class ComDuvida(ComVariasLinhas):
    COM = ComComConsulta

    def setUp(self) -> None:
        self.eventos = _Eventos()
        self.registo: list[str] = []
        super().setUp()

    def nova_conversa(self, produtos, **portas: Any) -> None:
        # O COM do ensaio nasce no `super()`: o cliente so o le quando pergunta.
        cliente = SimpleNamespace(chamar=lambda *pedido: self.com.cliente().chamar(*pedido))
        incertas = EncomendasIncertas(cliente, self.eventos.abrir, aviso=self.registo.append)
        super().nova_conversa(produtos, incertas=incertas, **portas)

    def confirmar(self) -> str:
        self.diz("quero comprar uma camisa azul")
        return self.opcao("Confirmar")

    def fica_em_duvida(self) -> tuple[str, dict[str, Any]]:
        """O COM cai no «Confirmar» e na pergunta."""
        botao = self.confirmar()
        self.com.avarias["/internal/create-order"] = [EM_BAIXO] * 2
        self.com.avarias[ROTA] = [EM_BAIXO]
        return botao, self.toca(botao)


class TestOTurno(ComDuvida):
    def test_perdida_a_resposta_pergunta_logo_e_diz_o_numero(self) -> None:
        """Feliz: criada, a resposta perde-se, a consulta encontra-a, e ha uma so encomenda."""
        botao = self.confirmar()
        self.com.perder = 2
        final = self.toca(botao)
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertEqual(self.com.quantas(ROTA), 1)
        self.assertIn(NUMERO, self.texto)
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertNotIn("criacao_incerta", final["cart"])
        self.assertEqual(self.eventos.emitidos, [])

    def test_sem_queda_nao_se_pergunta_nem_se_muda_o_texto(self) -> None:
        self.toca(self.confirmar())
        self.assertEqual(self.com.quantas(ROTA), 0)
        self.assertNotIn(NUMERO, self.texto)

    def test_antes_da_escrita_fica_a_duvida_escrita_e_nao_ha_encomenda(self) -> None:
        _, final = self.fica_em_duvida()
        self.assertEqual(self.com.encomendas, {})
        self.assertIn(TEXTOS_DA_INCERTA["a_confirmar"], self.texto)
        self.assertFalse([b for b in self.botoes if b.startswith("confirm:")])
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertTrue(final["cart"]["criacao_incerta"])
        [emitido] = self.eventos.emitidos
        cart = final["cart"]
        self.assertEqual(
            emitido[5:],
            (tentativa_id(final["turn_id"]), cart["draft_id"], cart["draft_version"], cart["cart_id"]),
        )
        self.assertNotIn(final["turn_id"], emitido)
        self.assertIn("com_indisponivel", self.registo)

    def test_um_inexistente_logo_a_seguir_nao_se_afirma(self) -> None:
        """O pedido pode vir ainda a caminho do COM: fica por confirmar."""
        botao = self.confirmar()
        self.com.avarias["/internal/create-order"] = [EM_BAIXO] * 2
        self.toca(botao)
        self.assertEqual(self.com.quantas(ROTA), 1)
        self.assertEqual(len(self.eventos.emitidos), 1)

    def test_sem_poder_escrever_a_duvida_vai_a_uma_pessoa(self) -> None:
        botao = self.confirmar()
        self.com.avarias["/internal/create-order"] = [EM_BAIXO] * 2
        self.com.avarias[ROTA] = [EM_BAIXO]
        self.eventos.erro = RuntimeError("base em baixo")
        final = self.conversa.turno(botao=botao)
        self.assertIsNotNone(final["handoff"])
        self.assertTrue(final["cart"]["criacao_incerta"])

    def test_confirmar_outra_vez_e_a_mesma_encomenda(self) -> None:
        """Concorrente: a primeira escreveu; o segundo toque leva a mesma chave."""
        botao = self.confirmar()
        self.com.perder = 2
        self.com.avarias[ROTA] = [EM_BAIXO]
        self.toca(botao)
        final = self.toca(botao)
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertIn(NUMERO, self.texto)
        self.assertNotIn("incerta", final["cart"])

    def test_o_turno_repetido_nao_acerta_o_carrinho_antes_de_criar(self) -> None:
        botao = self.confirmar()
        self.com.avarias["/internal/create-order"] = [EM_BAIXO] * 2
        self.com.avarias[ROTA] = [EM_BAIXO]
        wamid = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggREPETIDO"
        self.toca(botao, wamid=wamid)
        self.toca(botao, wamid=wamid)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_turno_seguinte_sabe_que_ela_existe(self) -> None:
        botao = self.confirmar()
        self.com.perder = 2
        self.com.avarias[ROTA] = [EM_BAIXO]
        self.toca(botao)
        final = self.diz("quero um saco arroz")
        self.assertEqual(self.linhas(final), {ARROZ: 1})
        self.assertNotIn("criacao_incerta", final["cart"])

    def test_nao_existindo_o_carrinho_volta_a_poder_confirmar_se(self) -> None:
        self.fica_em_duvida()
        self.conversa.relogio.agora += 60
        final = self.diz("quero comprar uma camisa azul")
        self.assertNotIn("criacao_incerta", final["cart"])
        self.toca(self.opcao("Ficar com 1"))  # KAM-685
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_confirmar_de_quem_soube_que_nao_ficou_nao_fica_sem_saida(self) -> None:
        """I1. O preco ou o stock mudaram entretanto: o carrinho volta a propor-se."""
        for erro in ("PRICE_CHANGED", "OUT_OF_STOCK"):
            with self.subTest(erro):
                self.setUp()
                botao, _ = self.fica_em_duvida()
                self.conversa.relogio.agora += 60
                self.com.avarias["/internal/create-order"] = [(409, erro)]
                final = self.toca(botao)
                self.assertNotIn("criacao_incerta", final["cart"])
                self.toca(self.opcao("Confirmar"))
                self.assertEqual(len(self.com.encomendas), 1)

    def test_enquanto_se_pergunta_nao_se_monta_outro_carrinho(self) -> None:
        """Dinheiro: as mesmas camisas noutro rascunho eram a segunda encomenda."""
        for escreve in ("quero 2 camisa azul", "quero um saco arroz"):
            with self.subTest(escreve):
                self.setUp()
                botao, antes = self.fica_em_duvida()
                self.com.avarias[ROTA] = [EM_BAIXO]
                final = self.diz(escreve)
                self.assertIn(TEXTOS_DO_CARRINHO["por_verificar"], self.texto)
                self.assertEqual(final["cart"], antes["cart"])
                self.assertFalse([b for b in self.botoes if b.startswith("confirm:")])
                self.conversa.relogio.agora += 60
                self.toca(botao)
                self.assertEqual(len(self.com.encomendas), 1)

    def test_passado_o_prazo_da_duvida_ja_se_pode_comprar(self) -> None:
        self.fica_em_duvida()
        self.conversa.relogio.agora += i.DEGRAUS_S[-1]
        self.com.avarias[ROTA] = [EM_BAIXO]
        self.assertEqual(self.linhas(self.diz("quero um saco arroz")), {ARROZ: 1})

    def test_cancelar_durante_a_duvida_nao_larga_nem_promete(self) -> None:
        for escreve in ("cancelar", "quero cancelar o pedido"):
            with self.subTest(escreve):
                self.setUp()
                botao, antes = self.fica_em_duvida()
                self.com.avarias[ROTA] = [EM_BAIXO]
                final = self.diz(escreve)
                self.assertIn(TEXTOS_DO_CANCELAMENTO["por_confirmar"], self.texto)
                self.assertEqual((final["cart"], final["stage"]), (antes["cart"], antes["stage"]))
                # O «Confirmar» de quem lhe disser que nao ficou registado ainda vale.
                self.conversa.relogio.agora += 60
                self.toca(botao)
                self.assertEqual(len(self.com.encomendas), 1)

    def test_cancelar_durante_a_duvida_tambem_nao_larga_o_guardado(self) -> None:
        """O carrinho guardado (KAM-393) e o mesmo: largava-se, e dizia-se que sim."""
        guardados = mock.Mock()
        guardados.ler.return_value, guardados.largar.return_value = None, True
        guardados.guardar.return_value = (str(uuid.uuid4()), False)
        self.nova_conversa(_loja(), carrinhos_guardados=guardados)
        self.fica_em_duvida()
        guardados.largar.reset_mock()
        self.com.avarias[ROTA] = [EM_BAIXO]
        self.diz("cancelar")
        guardados.largar.assert_not_called()


class PortaDeEnsaio:
    """As respostas da consulta, por ordem; a ultima repete-se. Uma excepcao levanta-se."""

    def __init__(self, *respostas: Any) -> None:
        self.respostas = list(respostas)
        self.pedidos: list[dict[str, Any]] = []
        self.registo: list[str] = []

    def avisar(self, motivo: str) -> None:
        self.registo.append(motivo)

    def situacao(self, **pedido: Any) -> Any:
        self.pedidos.append(pedido)
        resposta = self.respostas.pop(0) if len(self.respostas) > 1 else self.respostas[0]
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


CAIU = IncertaPorLer("com_indisponivel")
NAO_HA = i.Situacao("inexistente", CHAVE)
A_NASCER = i.Situacao("a_decorrer", CHAVE)


def ha(estado: str = "criada") -> i.Situacao:
    return i.Situacao("criada", CHAVE, str(uuid.uuid4()), NUMERO, estado)


class TestAVerificacao(ComGuardados):
    def comecar(self, *respostas: Any, **conversa: Any) -> None:
        super().comecar(**conversa)
        self.porta = PortaDeEnsaio(*(respostas or (NAO_HA,)))
        self.flags = {"por_confirmar": self.porta}
        self.inicio = self.agora
        self.evento = self.duvida(1)

    def duvida(self, seq: int, **payload: Any) -> dict[str, Any]:
        quando = datetime.fromtimestamp(self.agora, timezone.utc).isoformat()
        return envelope_cru(
            id=str(uuid.uuid4()), tipo=TIPO_DA_INCERTA, versao=1, ocorrido_em=quando, registado_em=quando,
            agregado={"tipo": "conversation", "id": CONVERSA, "seq": seq},
            payload={
                "thread_id": f"{TENANT}:{CONTACTO}", "conversation_id": CONVERSA, "contact_id": CONTACTO,
                "tentativa_id": str(uuid.uuid4()), "draft_id": "a1b2c3d4", "draft_version": 2,
                "cart_id": "C7H3Q9ABCDEFGHJKMNPQRSTVWX", **payload,
            },
        )

    def aos(self, segundos: float) -> str | EntregaPorRepetir:
        self.agora = self.servidor.agora = self.inicio + segundos
        try:
            return self.entrega(self.evento)
        except EntregaPorRepetir as espera:
            return espera

    def espera(self, segundos: float, ate: int) -> None:
        saiu = self.aos(segundos)
        self.assertIsInstance(saiu, EntregaPorRepetir, saiu)
        self.assertEqual(saiu.atraso_ms, round((ate - segundos) * 1000))
        self.assertEqual(saiu.espera_desde, str(int(self.inicio * 1000)))
        self.assertEqual((self.textos, self.passagens.pedidos, self.servidor.dlq), ([], [], []))

    def test_antes_do_primeiro_degrau_nem_pergunta(self) -> None:
        self.espera(1, 10)
        self.assertEqual(self.porta.pedidos, [])

    def test_a_segunda_consulta_encontra_e_sai_uma_so_mensagem(self) -> None:
        """Transitoria e timeout: a primeira nao responde, a segunda resolve."""
        self.comecar(CAIU, ha())
        self.espera(10, 30)
        self.assertEqual(self.porta.registo, ["com_indisponivel", "proxima_tentativa"])
        self.assertEqual(self.aos(30), "aplicado")
        self.assertEqual(self.textos, [i.TEXTOS_DA_INCERTA["registado"].format(numero_publico=NUMERO)])
        self.assertEqual(self.aos(31), "duplicado")
        self.assertEqual(len(self.textos), 1)
        [pedido] = {tuple(sorted(p.items())) for p in self.porta.pedidos}
        self.assertEqual(
            {c: v for c, v in pedido if c != "turn_id"},
            {"tenant_id": TENANT, "contact_id": CONTACTO, "draft_id": "a1b2c3d4", "draft_version": 2},
        )

    def test_nunca_criada_so_se_diz_passado_o_prazo_do_pedido(self) -> None:
        """Permanente: a verificacao diz que nao ficou, com o botao do mesmo carrinho."""
        self.espera(10, 30)
        self.assertEqual(self.aos(30), "aplicado")
        [chamada] = self.outbound.chamadas
        self.assertEqual(chamada["notificacao"].texto, i.TEXTOS_DA_INCERTA["nao_registado"])
        self.assertEqual(
            chamada["notificacao"].botoes, ("confirm:C7H3Q9ABCDEFGHJKMNPQRSTVWX", "falar_com_humano")
        )
        self.assertTrue(chamada["notificacao"].so_na_janela)

    def test_sem_resposta_ate_ao_fim_passa_a_uma_pessoa(self) -> None:
        self.comecar(CAIU)
        for agora, seguinte in ((10, 30), (30, 90), (90, 180), (180, 300)):
            self.espera(agora, seguinte)
        self.assertEqual(self.aos(300), "aplicado")
        [pedido] = self.passagens.pedidos
        self.assertIn("draft_id=a1b2c3d4; draft_version=2", pedido["resumo"])
        self.assertEqual(self.textos, [])

    def test_o_texto_da_passagem_vale_ate_o_com_dizer_o_que_houve(self) -> None:
        """KAM-476: o HND pergunta-o quando a passagem so abre mais tarde."""
        self.comecar(CAIU)
        self.aos(300)
        [pedido] = self.passagens.pedidos
        self.servidor.arquivo[self.evento["id"]] = self.evento
        for agora, vale in ((CAIU, True), (A_NASCER, True), (ha(), False), (NAO_HA, False)):
            with self.subTest(agora):
                self.assertIs(self.ainda_vale(pedido, agora), vale)
        mais_nova = self.duvida(2)
        self.servidor.arquivo[mais_nova["id"]] = mais_nova
        self.assertIs(self.ainda_vale(pedido, A_NASCER), False)

    def ainda_vale(self, pedido: dict[str, Any], resposta: Any) -> bool:
        consumidor = monta(self.servidor, encomendas=None, por_confirmar=PortaDeEnsaio(resposta), agora=self.agora)
        return consumidor.mensagem_ainda_vale(
            tenant_id=TENANT,
            event_id=pedido["event_id"],
            mensagem_sha256=hashlib.sha256(pedido["mensagem"].encode()).hexdigest(),
        )

    def test_ainda_a_nascer_no_fim_leva_a_chave(self) -> None:
        self.comecar(A_NASCER)
        self.assertEqual(self.aos(300), "aplicado")
        self.assertIn(f"intent_key={CHAVE}", self.passagens.pedidos[0]["resumo"])

    def test_o_numero_que_ja_se_disse_nao_se_repete(self) -> None:
        self.comecar(ha())
        depois = datetime.fromtimestamp(self.inicio + 5, timezone.utc).isoformat()
        self.servidor.ditas.append((depois, f"Pedido n.º {NUMERO}"))
        self.assertEqual(self.aos(10), "aplicado")
        self.assertEqual((self.textos, self.porta.registo), ([], ["calado"]))

    def test_uma_encomenda_que_acabou_tem_aviso_proprio(self) -> None:
        for estado in ("cancelada", "expirada"):
            with self.subTest(estado):
                self.comecar(ha(estado))
                self.assertEqual(self.aos(10), "aplicado")
                self.assertEqual(self.textos, [])

    def test_uma_duvida_mais_nova_do_mesmo_rascunho_cala_esta(self) -> None:
        self.comecar(ha())
        for payload, sai in (({}, 0), ({"draft_version": 3}, 1)):
            with self.subTest(payload):
                self.comecar(ha())
                mais_nova = self.duvida(2, **payload)
                self.servidor.arquivo[mais_nova["id"]] = mais_nova
                self.assertEqual(self.aos(10), "aplicado")
                self.assertEqual(len(self.textos), sai)

    def test_espera_pela_resposta_do_turno(self) -> None:
        self.comecar(ha(), resposta_por_entregar=True)
        self.espera(10, 30)
        self.servidor.conversas[0].resposta_por_entregar = False
        self.assertEqual(self.aos(30), "aplicado")
        self.assertEqual(len(self.textos), 1)

    def test_com_um_colega_vai_uma_nota_em_cada_desfecho(self) -> None:
        for nome, resposta, aos, traz in (
            ("registado", ha(), 10, NUMERO), ("nao_registado", NAO_HA, 30, "não ficou registado"),
            ("por_saber", A_NASCER, 300, CHAVE),
        ):
            with self.subTest(nome):
                self.comecar(resposta, modo="humano")
                self.assertEqual(self.aos(aos), "entregue_ao_hnd")
                self.assertEqual((self.textos, self.passagens.pedidos), ([], []))
                [nota] = self.nota.textos
                self.assertIn(traz, nota)

    def test_com_o_dono_ou_em_pausa_espera_se_que_a_conversa_volte(self) -> None:
        self.comecar(ha(), modo="dono")
        self.espera(10, 30)
        self.servidor.conversas[0].modo = "bot"
        self.assertEqual(self.aos(30), "aplicado")
        self.assertEqual(len(self.textos), 1)

    def test_com_o_dono_ou_em_pausa_ate_ao_fim_a_resposta_sai_na_volta(self) -> None:
        for modo, resposta, traz in (
            ("dono", ha(), NUMERO), ("pausada", NAO_HA, "não ficou registado"), ("dono", CAIU, None),
        ):
            with self.subTest(modo=modo, traz=traz):
                self.comecar(resposta, modo=modo)
                self.assertEqual(self.aos(300), "aplicado")
                self.assertEqual((self.textos, self.passagens.pedidos, self.nota.textos), ([], [], []))
                self.assertEqual([l["estado"] for l in self.servidor.guardados.values()], [g.GUARDADO])
                self.passa_a("bot", tentativas=6)
                self.assertEqual(len(self.textos), int(traz is not None))
                self.assertEqual(len(self.passagens.pedidos), int(traz is None))
                if traz:
                    self.assertIn(traz, self.textos[0])
                self.assertEqual([l["estado"] for l in self.servidor.guardados.values()], [g.ENVIADO])

    def test_na_volta_o_com_em_baixo_repete_se_antes_de_chamar_uma_pessoa(self) -> None:
        self.comecar(CAIU, CAIU, ha(), modo="dono")
        self.aos(300)
        with self.assertRaises(EntregaPorRepetir):
            self.passa_a("bot")
        self.passa_a("bot", tentativas=2)
        self.assertEqual((len(self.textos), self.passagens.pedidos), (1, []))

    def test_na_volta_o_que_o_cliente_ja_soube_nao_se_repete(self) -> None:
        self.comecar(ha(), modo="dono")
        self.aos(300)
        depois = datetime.fromtimestamp(self.agora + 5, timezone.utc).isoformat()
        self.servidor.ditas.append((depois, f"Pedido n.º {NUMERO}"))
        self.passa_a("bot")
        self.assertEqual(self.textos, [])
        self.assertEqual([l["estado"] for l in self.servidor.guardados.values()], [g.CALADO])

    def test_a_passagem_sem_conversa_aberta_guarda_e_nao_vai_a_fila_de_mortos(self) -> None:
        self.comecar(A_NASCER, handoff_a_espera=True)
        self.nota.saiu = False
        self.assertEqual(self.aos(300), "aplicado")
        self.assertEqual([l["estado"] for l in self.servidor.guardados.values()], [g.GUARDADO])
        self.nota.saiu = True
        self.passa_a("humano")
        [nota] = [t for t in self.nota.textos if g.NOTA_ABERTURA in t]
        self.assertIn(f"intent_key={CHAVE}", nota)
        self.assertEqual((self.textos, self.servidor.dlq), ([], []))

    def test_o_chatwoot_em_baixo_repete_se_e_no_fim_guarda(self) -> None:
        self.comecar(ha(), modo="humano")
        self.nota.erro = HandoffIndisponivel("nota_503")
        self.assertIsInstance(self.aos(10), EntregaPorRepetir)
        self.assertEqual(self.servidor.guardados, {})
        self.assertEqual(self.entrega(self.evento, tentativas=6), "aplicado")
        self.assertEqual([l["estado"] for l in self.servidor.guardados.values()], [g.GUARDADO])

    def test_contactos_fundidos_perguntam_com_o_que_confirmou(self) -> None:
        novo = str(uuid.uuid4())
        self.comecar(ha())
        self.servidor.fundidos[CONTACTO] = novo
        self.servidor.conversas[0].contact_id = novo
        self.assertEqual(self.aos(10), "aplicado")
        self.assertEqual(self.porta.pedidos[0]["contact_id"], CONTACTO)
        self.assertEqual(self.outbound.chamadas[0]["notificacao"].contact_id, novo)

    def test_sem_com_a_entrega_falha_e_repete_se(self) -> None:
        self.flags = {"por_confirmar": None}
        saiu = self.aos(10)
        self.assertIsInstance(saiu, EntregaPorRepetir)
        self.assertIsNone(getattr(saiu, "espera_desde", None))


class TestOsDegraus(unittest.TestCase):
    def test_cabem_antes_de_o_reconciliador_repetir_a_entrega(self) -> None:
        """O reconciliador volta a por na fila o que passou dez minutos sem consumo."""
        self.assertLess(max(i.DEGRAUS_S), 600)
        self.assertEqual(sorted(i.DEGRAUS_S), list(i.DEGRAUS_S))

    def test_um_corpo_que_nao_se_le_nao_diz_nada(self) -> None:
        class Cliente:
            corpo: Any = {}

            def chamar(self, *_: Any) -> Any:
                return self.corpo

        cliente = Cliente()
        porta = EncomendasIncertas(cliente, lambda: None)
        for corpo in ({}, {"situacao": "outra", "intent_key": "x"}, {"situacao": "criada", "intent_key": "x"}):
            with self.subTest(corpo), self.assertRaises(IncertaPorLer):
                cliente.corpo = corpo
                porta.situacao(tenant_id=TENANT, contact_id=CONTACTO, draft_id="a", draft_version=1, turn_id="t")


if __name__ == "__main__":
    unittest.main()
