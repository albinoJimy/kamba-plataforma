"""A referencia e o aviso de paga ao cliente (KAM-284), sem base e sem COM.

Os tres testes que o bloco pede, e o que os sustenta:

* **a referencia igual a da cobranca, e vermelho com um valor trocado** — o texto
  sai do *renderer* com os *facts* da leitura do COM, e a camada 2 recusa um
  texto com outro numero (`TestTextoDaReferencia`);
* **a repeticao de cada evento** — o `payment.reference_issued` e o `order.paid`
  repetidos dao `duplicado` e uma so notificacao; o `payment.confirmed` ja nao
  fala com o cliente (`TestConsumoDaReferencia`, `TestAvisoDePaga`);
* **o contacto que nao se resolve** — a leitura que falha segue a escada ate a
  DLQ, com um motivo que nao e o de «sem conversa» (`TestContactoPorResolver`).

O SQL da leitura corre contra a base em `db/tests/test_referencia_ao_cliente.py`.
Os numeros sao ficticios (serie 999).
"""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from kamba_agr import metricas as m
from kamba_agr.eventos import dlq, handlers, notificacao as notif, turnos
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos.consumo import ConsumidorDeEventos, EntregaPorRepetir
from kamba_agr.guardas import veredicto_de_saida
from kamba_agr.tls.especificacoes import ErroDeBackend
from kamba_agr.validador.veredicto import validar
from kamba_core.eventos import TENTATIVAS

from base_de_eventos import ContactoFixo, HndEspiao, OutboundEspiao
from test_eventos import (
    CONTACTO,
    CONVERSA,
    EVENTO,
    PAYLOAD_DO_PAGAMENTO,
    TENANT,
    _entitlement,
    com_conversa,
    corpo,
    envelope_cru,
    tabela_do_registo,
)

ORDEM = CONTACTO  # o `order_id` do envelope de ensaio
COBRANCA = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
LIDO_EM = "2026-12-02T10:00:00.000Z"

TEXTO_ESPERADO = (
    "Para pagar o seu pedido, use Pagamentos por Referencia no Multicaixa Express ou num ATM.\n"
    "Entidade: 09999\n"
    "Referencia: 999 000 123\n"
    "Total: 24 500 Kz\n"
    "Pode pagar ate:\n"
    "03/12/2026 as 14h30"
)


def cobranca(**mudancas) -> enc.Cobranca:
    valores = {
        "charge_id": COBRANCA,
        "entidade": "09999",
        "referencia": "999000123",
        "valor_minor": 2_450_000,
        "currency": "AOA",
        "valida_ate": "2026-12-03T13:30:00.000Z",
    }
    valores.update(mudancas)
    return enc.Cobranca(**valores)


def leitura(estado: str = "aguarda_pagamento", com_cobranca: bool = True, **mudancas) -> enc.LeituraDaEncomenda:
    return enc.LeituraDaEncomenda(
        order_id=ORDEM,
        estado=estado,
        contact_id=CONTACTO,
        cobranca=cobranca(**mudancas) if com_cobranca else None,
        lido_em=LIDO_EM,
    )


def envelope_da_referencia(**mudancas) -> dict:
    return envelope_cru(
        tipo="payment.reference_issued",
        payload={
            "order_id": ORDEM,
            "provider": "proxypay",
            # **O payload mente de proposito**: os numeros que saem sao os da
            # leitura, e um ensaio que os visse no texto apanhava a forma errada.
            "referencia": "999000777",
            "valor_minor": 1,
            "currency": "AOA",
            "expira_at": "2026-12-09T09:00:00.000Z",
        },
        **mudancas,
    )


def envelope_de_paga() -> dict:
    return envelope_cru(
        tipo="order.paid",
        payload={"order_id": ORDEM, "valor_minor": 2_450_000, "currency": "AOA", "paga_via": "provider_autenticado"},
    )


class EncomendaFixa:
    """A `PortaDaEncomenda`, com o que lhe pediram e o que devolve."""

    def __init__(self, resposta: enc.LeituraDaEncomenda | None = None, erro: Exception | None = None) -> None:
        self.resposta = resposta or leitura()
        self.erro = erro
        self.pedidos: list[dict] = []

    def ler(self, *, tenant_id: str, order_id: str, event_id: str) -> enc.LeituraDaEncomenda:
        self.pedidos.append({"tenant_id": tenant_id, "order_id": order_id, "event_id": event_id})
        if self.erro is not None:
            raise self.erro
        return self.resposta


def monta(servidor, *, encomendas, outbound=None, hnd=None, contactos=None) -> ConsumidorDeEventos:
    """O consumidor do Vendedor real, sobre a base falsa do `base_de_eventos.py`."""
    return ConsumidorDeEventos(
        tabela=tuple(c for c in tabela_do_registo() if c.vertical == "vendedor"),
        trancas=__import__("base_de_eventos").TrancaFalsa(),
        conversas=turnos.LeitorDeConversas(servidor.abrir),
        abrir_ligacao=servidor.abrir,
        fila_de_mortos=dlq.FilaDeMortos(servidor.abrir, metricas=m.METRICAS),
        notificador=notif.Notificador(
            cliente=outbound or OutboundEspiao(), dono=hnd or HndEspiao(), metricas=m.METRICAS
        ),
        ler_entitlement=_entitlement(servidor),
        contactos=contactos or ContactoFixo(CONTACTO),
        encomendas=encomendas,
        metricas=m.METRICAS,
        relogio=lambda: 1_793_000_000.0,
    )


# ===========================================================================
# A referencia igual a da cobranca, e vermelho com um valor trocado
# ===========================================================================


class TestTextoDaReferencia(unittest.TestCase):
    def test_o_texto_cita_os_quatro_numeros_da_cobranca(self) -> None:
        texto, parametros = handlers.texto_da_referencia(cobranca(), LIDO_EM)
        self.assertEqual(texto, TEXTO_ESPERADO)
        self.assertEqual(parametros, ("09999", "999 000 123", "24 500 Kz", "03/12/2026 as 14h30"))

    def test_cada_numero_vem_da_cobranca_e_muda_com_ela(self) -> None:
        """Mudar um valor na cobranca muda-o no texto: nada vem de uma constante."""
        outra = cobranca(entidade="09998", referencia="999000124", valor_minor=1_000_050, valida_ate="2026-12-04T08:05:00Z")
        texto, _ = handlers.texto_da_referencia(outra, LIDO_EM)
        for parte in ("Entidade: 09998", "Referencia: 999 000 124", "Total: 10 000,50 Kz", "04/12/2026 as 09h05"):
            self.assertIn(parte, texto)
        for velha in ("09999", "999 000 123", "24 500", "03/12/2026"):
            self.assertNotIn(velha, texto)

    def test_vermelho_com_um_valor_trocado(self) -> None:
        """A camada 2 confere o texto contra a cobranca: um numero trocado nao passa."""
        facts = handlers._facts_da_cobranca(cobranca(), LIDO_EM)
        self.assertTrue(validar(TEXTO_ESPERADO, facts).ok)
        trocas = {
            "a entidade": ("Entidade: 09999", "Entidade: 09998"),
            "a referencia": ("Referencia: 999 000 123", "Referencia: 999 000 124"),
            "o valor": ("Total: 24 500 Kz", "Total: 24 600 Kz"),
            "o prazo": ("03/12/2026 as 14h30", "04/12/2026 as 14h30"),
            # Os dois numeros certos, nas linhas trocadas: o vinculo e pelo rotulo.
            "as duas linhas": (
                "Entidade: 09999\nReferencia: 999 000 123",
                "Entidade: 999 000 123\nReferencia: 09999",
            ),
        }
        for nome, (certo, errado) in trocas.items():
            with self.subTest(trocado=nome):
                self.assertFalse(validar(TEXTO_ESPERADO.replace(certo, errado), facts).ok)

    def test_a_referencia_de_outra_cobranca_nao_sustenta_esta(self) -> None:
        """O numero tem de ser o do *fact* do `kind` certo, e nao um numero qualquer."""
        facts = handlers._facts_da_cobranca(cobranca(referencia="999000124"), LIDO_EM)
        self.assertFalse(validar(TEXTO_ESPERADO, facts).ok)

    def test_um_renderer_que_erre_um_numero_e_travado_pela_camada_2(self) -> None:
        """A camada 2 e a rede de seguranca: um *renderer* com defeito nao passa.

        Com o *renderer* certo ela nunca recusa, e e por isso que se mede com um
        que erra — senao a guarda podia sair do codigo e ninguem dava por isso.
        """
        from kamba_agr.validador import render

        def errado(blocos, facts=(), ofertas=()):
            return render.Renderizacao(texto=TEXTO_ESPERADO.replace("999 000 123", "999 000 124"))

        with mock.patch.object(render, "renderizar", errado):
            with self.assertRaises(handlers.ReferenciaRecusada) as recusada:
                handlers.texto_da_referencia(cobranca(), LIDO_EM)
        self.assertEqual(str(recusada.exception), "numero_sem_fact")

    def test_uma_conta_sem_entidade_nao_manda_a_referencia(self) -> None:
        with self.assertRaises(handlers.ReferenciaRecusada):
            handlers.texto_da_referencia(cobranca(entidade=None), LIDO_EM)

    def test_uma_referencia_que_nao_e_so_digitos_nao_sai(self) -> None:
        for mau in ("999-000-123", "", "99900012a"):
            with self.subTest(referencia=mau), self.assertRaises(handlers.ReferenciaRecusada):
                handlers.texto_da_referencia(cobranca(referencia=mau), LIDO_EM)

    def test_a_guarda_de_saida_deixa_sair_o_texto(self) -> None:
        """A guarda nao corre nas notificacoes; mede-se para que o KAM-287 o veja."""
        self.assertEqual(veredicto_de_saida(TEXTO_ESPERADO), "ok")


# ===========================================================================
# O consumo: adia antes de pagar, manda uma vez, e nao manda o que ja nao paga
# ===========================================================================


class TestConsumoDaReferencia(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()

    def test_manda_a_referencia_da_leitura_e_nao_a_do_payload(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        encomendas = EncomendaFixa()
        desfecho = asyncio.run(
            monta(servidor, encomendas=encomendas, outbound=outbound).entregar(corpo(envelope_da_referencia()))
        )
        self.assertEqual(desfecho.desfecho, "aplicado")
        [chamada] = outbound.chamadas
        self.assertEqual(chamada["notificacao"].texto, TEXTO_ESPERADO)
        self.assertEqual(chamada["notificacao"].contact_id, CONTACTO)
        self.assertEqual(chamada["notificacao"].conversation_id, CONVERSA)
        self.assertEqual(chamada["notificacao"].template, "payment.reference_issued")
        self.assertNotIn("999 000 777", chamada["notificacao"].texto)
        self.assertEqual(chamada["chave"], f"agr_vendedor:{EVENTO}:notificar_cliente")
        # A leitura vai com o tenant do envelope e o `order_id` do payload.
        self.assertEqual(encomendas.pedidos, [{"tenant_id": TENANT, "order_id": ORDEM, "event_id": EVENTO}])

    def test_o_contacto_e_o_da_leitura_e_nao_o_da_porta_do_agregado(self) -> None:
        """A referencia fala com o contacto da encomenda lida no COM, e so com ele."""
        outro = "4e6a2c1b-8d3f-4a57-9b20-6c1d3e5f7a89"
        servidor = com_conversa()
        servidor.conversas[0].contact_id = outro
        outbound = OutboundEspiao()
        contactos = ContactoFixo(CONTACTO)
        resposta = enc.LeituraDaEncomenda(
            order_id=ORDEM, estado="aguarda_pagamento", contact_id=outro, cobranca=cobranca(), lido_em=LIDO_EM
        )
        asyncio.run(
            monta(servidor, encomendas=EncomendaFixa(resposta), outbound=outbound, contactos=contactos).entregar(
                corpo(envelope_da_referencia())
            )
        )
        [chamada] = outbound.chamadas
        self.assertEqual(chamada["notificacao"].contact_id, outro)
        self.assertEqual(contactos.pedidos, [], "a porta do agregado nao e chamada")

    def test_repetir_o_evento_nao_manda_segundo_aviso(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        consumidor = monta(servidor, encomendas=EncomendaFixa(), outbound=outbound)
        primeiro = asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
        segundo = asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
        self.assertEqual((primeiro.desfecho, segundo.desfecho), ("aplicado", "duplicado"))
        self.assertEqual(len(outbound.chamadas), 1)
        self.assertEqual(servidor.dlq, [])

    def test_a_encomenda_que_ainda_nao_transitou_adia(self) -> None:
        for estado in handlers.ESTADOS_ANTES_DE_PAGAR:
            with self.subTest(estado=estado):
                servidor = com_conversa()
                outbound = OutboundEspiao()
                consumidor = monta(servidor, encomendas=EncomendaFixa(leitura(estado)), outbound=outbound)
                with self.assertRaises(EntregaPorRepetir) as adiada:
                    asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
                self.assertEqual(adiada.exception.codigo, "adiado")
                self.assertEqual(outbound.chamadas, [])
                self.assertEqual(servidor.consumidos, {}, "adiar nao marca o evento")

    def test_adiada_ate_ao_fim_da_escada_vai_para_a_dlq(self) -> None:
        servidor = com_conversa()
        consumidor = monta(servidor, encomendas=EncomendaFixa(leitura("criada")))
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope_da_referencia(), tentativas=TENTATIVAS)))
        self.assertEqual(desfecho.desfecho, "para_dlq")
        self.assertEqual(len(servidor.dlq), 1)

    def test_a_referencia_que_ja_nao_paga_nao_se_manda(self) -> None:
        """Paga, expirada, ou sem cobranca emitida: consome-se, e nao se manda nada."""
        casos = {
            "paga": leitura("paga"),
            "expirada": leitura("expirada"),
            "sem cobranca emitida": leitura(com_cobranca=False),
        }
        for nome, resposta in casos.items():
            with self.subTest(caso=nome):
                servidor = com_conversa()
                outbound = OutboundEspiao()
                desfecho = asyncio.run(
                    monta(servidor, encomendas=EncomendaFixa(resposta), outbound=outbound).entregar(
                        corpo(envelope_da_referencia())
                    )
                )
                self.assertEqual(desfecho.desfecho, "aplicado")
                self.assertEqual(outbound.chamadas, [])
                self.assertEqual(servidor.dlq, [])

    def test_um_numero_que_nao_passa_a_camada_2_vai_pela_escada(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        consumidor = monta(servidor, encomendas=EncomendaFixa(leitura(entidade=None)), outbound=outbound)
        with self.assertRaises(EntregaPorRepetir):
            asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope_da_referencia(), tentativas=TENTATIVAS)))
        self.assertEqual(desfecho.desfecho, "para_dlq")
        self.assertEqual(outbound.chamadas, [])


# ===========================================================================
# O aviso de paga: do `order.paid`, uma vez; o `payment.confirmed` so ao dono
# ===========================================================================


class TestAvisoDePaga(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()

    def test_o_order_paid_avisa_o_cliente_uma_vez(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        contactos = ContactoFixo(CONTACTO)
        consumidor = monta(servidor, encomendas=EncomendaFixa(), outbound=outbound, contactos=contactos)
        primeiro = asyncio.run(consumidor.entregar(corpo(envelope_de_paga())))
        segundo = asyncio.run(consumidor.entregar(corpo(envelope_de_paga())))
        self.assertEqual((primeiro.desfecho, segundo.desfecho), ("aplicado", "duplicado"))
        [chamada] = outbound.chamadas
        self.assertEqual(chamada["notificacao"].texto, "O seu pagamento foi confirmado. Vamos preparar o seu pedido.")
        self.assertEqual(chamada["notificacao"].template, "order.paid")
        # O contacto pelo agregado `order`, com o tenant do envelope.
        self.assertEqual(set(contactos.tenants), {TENANT})

    def test_o_payment_confirmed_e_o_manual_so_avisam_o_dono(self) -> None:
        for tipo in ("payment.confirmed", "payment.manual_confirmed"):
            with self.subTest(tipo=tipo):
                servidor = com_conversa()
                outbound = OutboundEspiao()
                hnd = HndEspiao()
                payload = dict(PAYLOAD_DO_PAGAMENTO)
                if tipo == "payment.manual_confirmed":
                    payload = {k: payload[k] for k in ("order_id", "valor_minor", "currency", "autenticacao")}
                consumidor = monta(servidor, encomendas=EncomendaFixa(), outbound=outbound, hnd=hnd)
                asyncio.run(consumidor.entregar(corpo(envelope_cru(tipo=tipo, payload=payload))))
                self.assertEqual(outbound.chamadas, [], "o cliente e avisado pelo order.paid")
                self.assertEqual([c["motivo"] for c in hnd.chamadas], [tipo])

    def test_o_vendedor_subscreve_os_dois_e_o_cliente_so_no_order_paid(self) -> None:
        do_vendedor = {c.tipo: c.notifica for c in tabela_do_registo() if c.vertical == "vendedor"}
        self.assertEqual(do_vendedor["order.paid"], ("cliente",))
        self.assertEqual(do_vendedor["payment.reference_issued"], ("cliente",))
        self.assertEqual(do_vendedor["payment.confirmed"], ("dono",))
        self.assertEqual(do_vendedor["payment.manual_confirmed"], ("dono",))


# ===========================================================================
# O contacto que nao se resolve
# ===========================================================================


class TestContactoPorResolver(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()

    def test_a_leitura_que_falha_segue_a_escada_ate_a_dlq(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        consumidor = monta(servidor, encomendas=EncomendaFixa(erro=enc.EncomendaPorLer("com_NOT_FOUND")), outbound=outbound)
        with self.assertRaises(EntregaPorRepetir) as repetir:
            asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
        self.assertEqual(repetir.exception.codigo, "falhou")
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope_da_referencia(), tentativas=TENTATIVAS)))
        self.assertEqual(desfecho.desfecho, "para_dlq")
        self.assertEqual(len(servidor.dlq), 1)
        self.assertEqual(outbound.chamadas, [])

    def test_sem_porta_ligada_a_referencia_nao_sai(self) -> None:
        """A omissao de producao, sem COM: levanta, e nao manda os numeros do payload."""
        with self.assertRaises(enc.EncomendaPorLer):
            enc.EncomendaPorLigar().ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        servidor = com_conversa()
        outbound = OutboundEspiao()
        consumidor = ConsumidorDeEventos(
            tabela=tuple(c for c in tabela_do_registo() if c.vertical == "vendedor"),
            trancas=__import__("base_de_eventos").TrancaFalsa(),
            conversas=turnos.LeitorDeConversas(servidor.abrir),
            abrir_ligacao=servidor.abrir,
            fila_de_mortos=dlq.FilaDeMortos(servidor.abrir, metricas=m.METRICAS),
            notificador=notif.Notificador(cliente=outbound, dono=HndEspiao(), metricas=m.METRICAS),
            ler_entitlement=_entitlement(servidor),
        )
        with self.assertRaises(EntregaPorRepetir):
            asyncio.run(consumidor.entregar(corpo(envelope_da_referencia())))
        self.assertEqual(outbound.chamadas, [])

    def test_sem_conversa_nao_se_confunde_com_a_leitura_que_falha(self) -> None:
        """«Sem contacto» e «sem conversa» sao dois motivos, e nao um."""
        envelope = __import__("kamba_agr.eventos.envelope", fromlist=["ler_envelope"]).ler_envelope(
            envelope_da_referencia()
        )
        subscricao = next(
            c for c in tabela_do_registo() if c.vertical == "vendedor" and c.tipo == "payment.reference_issued"
        )
        with self.assertRaises(handlers.ContactoPorResolver) as sem_conversa:
            handlers.accoes_de(envelope, subscricao=subscricao, contact_id=CONTACTO, conversation_id=None, encomenda=leitura())
        self.assertEqual(str(sem_conversa.exception), "conversa_nao_encontrada")
        with self.assertRaises(handlers.ContactoPorResolver) as sem_leitura:
            handlers.accoes_de(envelope, subscricao=subscricao, contact_id=CONTACTO, conversation_id=CONVERSA)
        self.assertEqual(str(sem_leitura.exception), "referencia_sem_leitura")


# ===========================================================================
# A porta pelo COM
# ===========================================================================


class ClienteDoComFalso:
    """O `ClienteDoCom.chamar`, com o que lhe pediram e o que devolve."""

    def __init__(self, valor=None, erro: Exception | None = None) -> None:
        self.valor = valor
        self.erro = erro
        self.chamadas: list[dict] = []

    def chamar(self, rota, ctx, corpo_, timeout_ms):
        self.chamadas.append({"rota": rota, "tenant_id": ctx.tenant_id, "trace": ctx.turn_id, "corpo": dict(corpo_)})
        if self.erro is not None:
            raise self.erro
        return self.valor


RESPOSTA = {
    "orderId": ORDEM,
    "estado": "aguarda_pagamento",
    "contactId": CONTACTO,
    "cobranca": {
        "chargeId": COBRANCA,
        "entidade": "09999",
        "referencia": "999000123",
        "valorMinor": "2450000",
        "currency": "AOA",
        "validaAte": "2026-12-03T13:30:00.000Z",
    },
    "lidoEm": LIDO_EM,
}


class TestEncomendaPeloCom(unittest.TestCase):
    def test_le_a_rota_com_o_tenant_e_devolve_a_leitura(self) -> None:
        cliente = ClienteDoComFalso(RESPOSTA)
        lida = enc.EncomendaPeloCom(cliente).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        self.assertEqual(lida, leitura())
        self.assertEqual(
            cliente.chamadas,
            [{"rota": "/internal/order-payment-reference", "tenant_id": TENANT, "trace": EVENTO, "corpo": {"order_id": ORDEM}}],
        )

    def test_uma_resposta_de_outra_encomenda_e_recusada(self) -> None:
        outra = {**RESPOSTA, "orderId": "5d8b3e14-2c7a-4f69-91b8-0e4d6a3c7f21"}
        with self.assertRaises(enc.EncomendaPorLer):
            enc.EncomendaPeloCom(ClienteDoComFalso(outra)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)

    def test_respostas_fora_da_forma_sao_recusadas(self) -> None:
        maus = {
            "sem contacto": {**RESPOSTA, "contactId": ""},
            "valor negativo": {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "valorMinor": -1}},
            "valor booleano": {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "valorMinor": True}},
            "valor com virgula": {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "valorMinor": "24500,00"}},
            "cobranca nao e objecto": {**RESPOSTA, "cobranca": "999000123"},
            "entidade vazia": {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "entidade": ""}},
        }
        for nome, resposta in maus.items():
            with self.subTest(caso=nome), self.assertRaises(enc.EncomendaPorLer):
                enc.EncomendaPeloCom(ClienteDoComFalso(resposta)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)

    def test_sem_cobranca_e_valido_e_a_entidade_nula_tambem(self) -> None:
        sem = enc.EncomendaPeloCom(ClienteDoComFalso({**RESPOSTA, "cobranca": None})).ler(
            tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO
        )
        self.assertIsNone(sem.cobranca)
        nula = {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "entidade": None}}
        lida = enc.EncomendaPeloCom(ClienteDoComFalso(nula)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        self.assertIsNone(lida.cobranca.entidade)

    def test_o_erro_do_com_e_a_rede_sobem_como_contacto_por_resolver(self) -> None:
        for erro, motivo in ((ErroDeBackend("NOT_FOUND"), "com_NOT_FOUND"), (OSError("rede"), "com_indisponivel")):
            with self.subTest(motivo=motivo):
                with self.assertRaises(handlers.ContactoPorResolver) as falhou:
                    enc.EncomendaPeloCom(ClienteDoComFalso(erro=erro)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
                self.assertEqual(str(falhou.exception), motivo)

    def test_o_contacto_de_uma_encomenda_e_o_da_leitura_e_outros_agregados_nao(self) -> None:
        porta = enc.EncomendaPeloCom(ClienteDoComFalso(RESPOSTA))
        self.assertEqual(porta.contacto_de("order", ORDEM, tenant_id=TENANT), CONTACTO)
        with self.assertRaises(handlers.ContactoPorResolver):
            porta.contacto_de("booking", ORDEM, tenant_id=TENANT)


if __name__ == "__main__":
    unittest.main()
