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
from kamba_agr.eventos.consultas import TECTO_DA_ESPERA_S
from kamba_core.eventos import TENTATIVAS
from kamba_core.eventos.consumo import atraso_da_tentativa_do_consumidor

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
    "Para pagar o seu pedido, use Pagamentos por Referência no Multicaixa Express ou num ATM.\n"
    "Entidade: 09999\n"
    "Referência: 999 000 123\n"
    "Total: 24 500 Kz\n"
    "Pode pagar até:\n"
    "03/12/2026 às 14h30"
)


def cobranca(**mudancas) -> enc.Cobranca:
    valores = {
        "charge_id": COBRANCA,
        "entidade": "09999",
        "referencia": "999000123",
        "valor_minor": 2_450_000,
        "currency": "AOA",
        "valida_ate": "2026-12-03T13:30:00.000Z",
        "provider": "proxypay",
    }
    valores.update(mudancas)
    return enc.Cobranca(**valores)


NUMERO_PUBLICO = "K7Q2M9XA"


def leitura(estado: str = "aguarda_pagamento", com_cobranca: bool = True, **mudancas) -> enc.LeituraDaEncomenda:
    return enc.LeituraDaEncomenda(
        order_id=ORDEM,
        estado=estado,
        contact_id=CONTACTO,
        cobranca=cobranca(**mudancas) if com_cobranca else None,
        lido_em=LIDO_EM,
        numero_publico=NUMERO_PUBLICO,
    )


def envelope_da_referencia(**mudancas) -> dict:
    return envelope_cru(
        tipo="payment.reference_issued",
        payload={
            "order_id": ORDEM,
            "provider": "proxypay",
            # **O payload mente de proposito** no valor e no prazo: os numeros que
            # saem sao os da leitura. A referencia e a da cobranca porque e o
            # correlador (`e_a_cobranca_do_evento`), e nunca se cita.
            "referencia": "999000123",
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


def monta(
    servidor, *, encomendas, outbound=None, hnd=None, contactos=None, pagamento_depois_do_registo=False, meios=False,
    revisao=False, incompletos=False, ha_outro_meio=None, passagens=None, nota=None, tabela=None,
    agora=1_793_000_000.0, comprovativo=False, ja_paguei=False, por_confirmar=None,
    fora_da_janela=False,
) -> ConsumidorDeEventos:
    """O consumidor do Vendedor real, sobre a base falsa do `base_de_eventos.py`."""
    return ConsumidorDeEventos(
        tabela=tabela or tuple(c for c in tabela_do_registo() if c.vertical == "vendedor"),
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
        relogio=lambda: agora,
        pagamento_depois_do_registo=pagamento_depois_do_registo,
        meios=meios,
        revisao=revisao,
        incompletos=incompletos,
        comprovativo=comprovativo,
        ja_paguei=ja_paguei,
        ha_outro_meio=ha_outro_meio,
        hnd=passagens,
        nota=nota,
        por_confirmar=por_confirmar,
        fora_da_janela=fora_da_janela,
    )


# ===========================================================================
# A referencia igual a da cobranca, e vermelho com um valor trocado
# ===========================================================================


class TestTextoDaReferencia(unittest.TestCase):
    def test_o_texto_cita_os_quatro_numeros_da_cobranca(self) -> None:
        texto, parametros = handlers.texto_da_referencia(cobranca(), LIDO_EM)
        self.assertEqual(texto, TEXTO_ESPERADO)
        self.assertEqual(parametros, ("09999", "999 000 123", "24 500 Kz", "03/12/2026 às 14h30"))

    def test_cada_numero_vem_da_cobranca_e_muda_com_ela(self) -> None:
        """Mudar um valor na cobranca muda-o no texto: nada vem de uma constante."""
        outra = cobranca(entidade="09998", referencia="999000124", valor_minor=1_000_050, valida_ate="2026-12-04T08:05:00Z")
        texto, _ = handlers.texto_da_referencia(outra, LIDO_EM)
        for parte in ("Entidade: 09998", "Referência: 999 000 124", "Total: 10 000,50 Kz", "04/12/2026 às 09h05"):
            self.assertIn(parte, texto)
        for velha in ("09999", "999 000 123", "24 500", "03/12/2026"):
            self.assertNotIn(velha, texto)

    def test_vermelho_com_um_valor_trocado(self) -> None:
        """A camada 2 confere o texto contra a cobranca: um numero trocado nao passa."""
        facts = handlers._facts_da_cobranca(cobranca(), LIDO_EM)
        self.assertTrue(validar(TEXTO_ESPERADO, facts).ok)
        trocas = {
            "a entidade": ("Entidade: 09999", "Entidade: 09998"),
            "a referencia": ("Referência: 999 000 123", "Referência: 999 000 124"),
            "o valor": ("Total: 24 500 Kz", "Total: 24 600 Kz"),
            "o prazo": ("03/12/2026 às 14h30", "04/12/2026 às 14h30"),
            # Os dois numeros certos, nas linhas trocadas: o vinculo e pelo rotulo.
            "as duas linhas": (
                "Entidade: 09999\nReferência: 999 000 123",
                "Entidade: 999 000 123\nReferência: 09999",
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
        """A guarda nao corre nas notificacoes; mede-se para que o KAM-287 o veja.

        Se vier a correr, recebe a referencia da cobranca como *fact* (KAM-287).
        """
        self.assertEqual(veredicto_de_saida(TEXTO_ESPERADO, referencias=("999000123",)), "ok")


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
        # O nome do *template* e o tipo na forma da Meta (`saida.FORMA_DO_TEMPLATE`).
        self.assertEqual(chamada["notificacao"].template, "payment_reference_issued")
        self.assertNotIn("09/12/2026", chamada["notificacao"].texto, "o prazo do payload nao sai")
        self.assertNotIn("0,01 Kz", chamada["notificacao"].texto, "o valor do payload nao sai")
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
        """`criada` (a primeira referencia) e `expirada` (a de uma tentativa nova)."""
        self.assertEqual(handlers.ESTADOS_ANTES_DE_PAGAR, ("criada", "expirada"))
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
        """Consome-se, e nao se manda nada: a referencia ja nao paga esta encomenda."""
        casos = {
            "paga": leitura("paga"),
            "pendente de confirmacao do dono": leitura("pendente_confirmacao"),
            "cancelada": leitura("cancelada"),
            "sem cobranca emitida": leitura(com_cobranca=False),
            # Outra tentativa ja emitida: o evento e da anterior, e a nova tem o seu.
            "a cobranca e de outra tentativa": leitura(referencia="999000124"),
            # O prazo passou no relogio da base: «pode pagar ate» uma data passada.
            "prazo passado": leitura(valida_ate="2026-12-02T09:59:59.000Z"),
            # A expirada sem a cobranca deste evento nao espera por nada.
            "expirada de outra tentativa": leitura("expirada", referencia="999000124"),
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
        self.assertEqual(chamada["notificacao"].template, "order_paid")
        # O contacto pelo agregado `order`, com o tenant do envelope.
        self.assertEqual(set(contactos.tenants), {TENANT})

    def test_o_contacto_que_falha_no_order_paid_segue_a_escada_ate_a_dlq(self) -> None:
        """O aviso de paga tambem: nao sobe do `entregar`, recua, e acaba na DLQ."""

        class ContactoQueFalha:
            def contacto_de(self, agregado_tipo, agregado_id, *, tenant_id):
                raise enc.EncomendaPorLer("com_indisponivel")

        servidor = com_conversa()
        outbound = OutboundEspiao()
        consumidor = monta(servidor, encomendas=EncomendaFixa(), outbound=outbound, contactos=ContactoQueFalha())
        with self.assertRaises(EntregaPorRepetir) as repetir:
            asyncio.run(consumidor.entregar(corpo(envelope_de_paga())))
        self.assertEqual(repetir.exception.codigo, "falhou")
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope_de_paga(), tentativas=TENTATIVAS)))
        self.assertEqual(desfecho.desfecho, "para_dlq")
        self.assertEqual(len(servidor.dlq), 1)
        self.assertEqual(outbound.chamadas, [])

    def test_o_contacto_do_order_paid_resolve_se_fora_da_event_loop(self) -> None:
        """A porta vai ao COM por HTTP sincrono: na loop, parava o `/internal/turn`."""
        import threading

        principal = threading.get_ident()
        threads: list[int] = []

        class ContactoQueRegista(ContactoFixo):
            def contacto_de(self, agregado_tipo, agregado_id, *, tenant_id):
                threads.append(threading.get_ident())
                return super().contacto_de(agregado_tipo, agregado_id, tenant_id=tenant_id)

        asyncio.run(
            monta(com_conversa(), encomendas=EncomendaFixa(), contactos=ContactoQueRegista(CONTACTO)).entregar(
                corpo(envelope_de_paga())
            )
        )
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], principal)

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
                self.assertEqual([t for _c, _e, t in hnd.registados], [tipo])
                self.assertEqual(len(hnd.chamadas), 1)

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
    "numeroPublico": NUMERO_PUBLICO,
    "estado": "aguarda_pagamento",
    "contactId": CONTACTO,
    "cobranca": {
        "chargeId": COBRANCA,
        "entidade": "09999",
        "referencia": "999000123",
        "valorMinor": "2450000",
        "currency": "AOA",
        "validaAte": "2026-12-03T13:30:00.000Z",
        "provider": "proxypay",
        "tentativa": 1,
        "instrucoes": None,
    },
    "lidoEm": LIDO_EM,
}


class TestPelaRespostaDoAgr(unittest.TestCase):
    """A porta real do cliente (a resposta do AGR), com a janela aberta e fechada.

    Os ensaios do consumo usam o `OutboundEspiao`, que aceita qualquer nome de
    *template*; a resposta do AGR recusa um fora da forma da Meta, e com a janela
    fechada as duas notificacoes deste ticket rebentavam ate a DLQ. Achado da
    revisao adversarial.
    """

    def test_as_duas_notificacoes_saem_com_a_janela_aberta_e_fechada(self) -> None:
        import datetime

        from kamba_agr.eventos.notificacao import Notificacao
        from kamba_agr.eventos.pela_resposta import NotificacaoPelaResposta
        from test_pela_resposta import AGORA, Base, Ligacao
        from test_pela_resposta import CONTACTO as CONTACTO_PR, CONVERSA as CONVERSA_PR, TENANT as TENANT_PR

        texto, parametros = handlers.texto_da_referencia(cobranca(), LIDO_EM)
        casos = (
            ("payment.reference_issued", texto, parametros),
            ("order.paid", handlers.TEXTOS[("vendedor", "order.paid")], ()),
        )
        for tipo, corpo_, params in casos:
            for janela, expira, esperado in (
                ("aberta", AGORA + datetime.timedelta(hours=3), "livre"),
                ("fechada", AGORA - datetime.timedelta(hours=1), "template"),
            ):
                with self.subTest(tipo=tipo, janela=janela):
                    base = Base(expira)
                    porta = NotificacaoPelaResposta(lambda base=base: Ligacao(base), relogio=lambda: AGORA)
                    notificacao = Notificacao(
                        contact_id=CONTACTO_PR,
                        conversation_id=CONVERSA_PR,
                        texto=corpo_,
                        template=handlers.template_do_evento(tipo),
                        parametros=params,
                    )
                    self.assertEqual(porta.notificar(tenant_id=TENANT_PR, notificacao=notificacao, chave="k"), esperado)


class TestContratoComOCom(unittest.TestCase):
    """As chaves que o AGR le sao as que o COM escreve, lidas do proprio TypeScript.

    Os dois lados tem duplos escritos a mao (o `RESPOSTA` daqui e a `LINHA` do
    ensaio TypeScript), e renomear uma chave so de um lado deixava as duas
    suites verdes. Achado da revisao adversarial.
    """

    def test_cada_chave_lida_esta_nas_interfaces_e_no_comoReferencia(self) -> None:
        from pathlib import Path

        fonte = (
            Path(__file__).resolve().parents[3] / "services" / "com" / "src" / "payments" / "referencia_ao_cliente.ts"
        ).read_text(encoding="utf-8")
        inicio = fonte.index("export function comoReferencia")
        projector = fonte[inicio : fonte.index("\n}\n", inicio)]
        for chave in (*RESPOSTA, *RESPOSTA["cobranca"]):
            with self.subTest(chave=chave):
                self.assertIn(f"readonly {chave}:", fonte)
                # `chave: valor` ou a forma curta `chave,` do TypeScript.
                self.assertRegex(projector, rf"\b{chave}\b\s*[:,]")
        # E o AGR le exactamente estas, nem mais nem menos.
        lida = enc.EncomendaPeloCom(ClienteDoComFalso(RESPOSTA)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        self.assertEqual(lida, leitura())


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

    def test_a_cobranca_manual_le_se_sem_referencia_e_as_outras_continuam_a_exigi_la(self) -> None:
        """KAM-318: so o `provider = 'manual'` dispensa a referencia."""
        manual = {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], **MANUAL_DO_COM}}
        lida = enc.EncomendaPeloCom(ClienteDoComFalso(manual)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        self.assertEqual(lida, leitura_manual(tentativa=2))
        self.assertTrue(lida.cobranca.manual)
        sem_referencia = {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "referencia": None}}
        with self.assertRaises(enc.EncomendaPorLer):
            enc.EncomendaPeloCom(ClienteDoComFalso(sem_referencia)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)
        for tentativa in (0, True, "1"):
            with self.subTest(tentativa=tentativa), self.assertRaises(enc.EncomendaPorLer):
                mau = {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], **MANUAL_DO_COM, "tentativa": tentativa}}
                enc.EncomendaPeloCom(ClienteDoComFalso(mau)).ler(tenant_id=TENANT, order_id=ORDEM, event_id=EVENTO)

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


# ===========================================================================
# KAM-318: a cobranca manual manda as instrucoes da conta e o aviso do M-9
# ===========================================================================

INSTRUCOES = "Transfira para a conta 999 da loja e responda «paguei»."

#: A cobranca manual como o COM a escreve (KAM-318): sem referencia.
MANUAL_DO_COM = {
    "entidade": None,
    "referencia": None,
    "provider": "manual",
    "tentativa": 2,
    "instrucoes": INSTRUCOES,
}


def leitura_manual(**mudancas) -> enc.LeituraDaEncomenda:
    valores = {"entidade": None, "referencia": None, "provider": "manual", "tentativa": 1, "instrucoes": INSTRUCOES}
    valores.update(mudancas)
    return leitura(**valores)


def envelope_manual(referencia: str = f"{COBRANCA}#1") -> dict:
    """O `payment.reference_issued` da cobranca manual: o `referencia` e a chave do *ledger*."""
    return envelope_cru(
        tipo="payment.reference_issued",
        payload={
            "order_id": ORDEM,
            "provider": "manual",
            "referencia": referencia,
            "valor_minor": 1,
            "currency": "AOA",
            "expira_at": "2026-12-09T09:00:00.000Z",
        },
    )


def _aviso_do_core_ts() -> str:
    """O `AVISOS.aoCliente` lido do proprio `manual.ts`: o oraculo fora do AGR."""
    import re
    from pathlib import Path

    fonte = (
        Path(__file__).resolve().parents[3] / "packages" / "core-ts" / "src" / "pagamentos" / "manual.ts"
    ).read_text(encoding="utf-8")
    bloco = re.search(r"aoCliente:\s*((?:\"[^\"]*\"\s*\+?\s*)+),", fonte)
    assert bloco is not None
    return "".join(re.findall(r"\"([^\"]*)\"", bloco.group(1)))


class TestCobrancaManual(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()

    def entregar(self, resposta, envelope=None, tentativas: int = 1, outbound=None):
        servidor = com_conversa()
        outbound = outbound or OutboundEspiao()
        consumidor = monta(servidor, encomendas=EncomendaFixa(resposta), outbound=outbound)
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope or envelope_manual(), tentativas=tentativas)))
        return desfecho, outbound, servidor

    def test_o_aviso_e_a_copia_fiel_do_core_ts(self) -> None:
        self.assertEqual(handlers.AVISO_DO_MANUAL_AO_CLIENTE, _aviso_do_core_ts())

    def test_manda_as_instrucoes_e_o_aviso_em_vez_de_entidade_e_referencia(self) -> None:
        desfecho, outbound, _ = self.entregar(leitura_manual())
        self.assertEqual(desfecho.desfecho, "aplicado")
        [chamada] = outbound.chamadas
        notificacao = chamada["notificacao"]
        self.assertEqual(
            notificacao.texto,
            # Achado 6: o valor exacto e o prazo, da cobranca.
            f"{INSTRUCOES}\n\nValor a transferir: 24 500 Kz\nPode pagar até: 03/12/2026 às 14h30\n\n"
            f"O pagamento do pedido {NUMERO_PUBLICO} é confirmado pela loja, não pela KAMBÁ. "
            "Um comprovativo enviado por mensagem não confirma pagamento.",
        )
        self.assertNotIn("Entidade", notificacao.texto)
        self.assertNotIn("Referência", notificacao.texto)
        # Sem *template* das instrucoes: os parametros de Entidade + Referencia nao vao, e so sai na janela.
        self.assertEqual(notificacao.parametros, ())
        self.assertTrue(notificacao.so_na_janela)

    def test_com_a_flag_leva_o_ja_paguei_desta_cobranca(self) -> None:
        """KAM-402. Desligada, a mensagem sai sem botao nenhum."""
        for ligada, esperado in ((True, (f"paguei:{COBRANCA}",)), (False, ())):
            outbound = OutboundEspiao()
            consumidor = monta(
                com_conversa(), encomendas=EncomendaFixa(leitura_manual()), outbound=outbound, ja_paguei=ligada
            )
            asyncio.run(consumidor.entregar(corpo(envelope_manual())))
            self.assertEqual(outbound.chamadas[0]["notificacao"].botoes, esperado)

    def test_a_referencia_proxypay_continua_igual_e_sai_tambem_por_template(self) -> None:
        servidor = com_conversa()
        outbound = OutboundEspiao()
        asyncio.run(monta(servidor, encomendas=EncomendaFixa(), outbound=outbound).entregar(corpo(envelope_da_referencia())))
        [chamada] = outbound.chamadas
        self.assertEqual(chamada["notificacao"].texto, TEXTO_ESPERADO)
        self.assertEqual(len(chamada["notificacao"].parametros), 4)
        self.assertFalse(chamada["notificacao"].so_na_janela)

    def test_conta_manual_sem_instrucoes_nao_manda_texto_vazio(self) -> None:
        """Como a referencia sem entidade: recua pela escada e acaba na DLQ, sem enviar."""
        for instrucoes in (None, "", "   \n "):
            with self.subTest(instrucoes=instrucoes):
                servidor = com_conversa()
                outbound = OutboundEspiao()
                consumidor = monta(servidor, encomendas=EncomendaFixa(leitura_manual(instrucoes=instrucoes)), outbound=outbound)
                with self.assertRaises(EntregaPorRepetir):
                    asyncio.run(consumidor.entregar(corpo(envelope_manual())))
                desfecho = asyncio.run(consumidor.entregar(corpo(envelope_manual(), tentativas=TENTATIVAS)))
                self.assertEqual(desfecho.desfecho, "para_dlq")
                self.assertEqual(outbound.chamadas, [])
        with self.assertRaises(handlers.ReferenciaRecusada) as recusa:
            handlers.texto_das_instrucoes(leitura_manual(instrucoes=" ").cobranca, NUMERO_PUBLICO)
        self.assertEqual(str(recusa.exception), "sem_instrucoes")

    def test_o_evento_correlaciona_pela_chave_do_ledger(self) -> None:
        """`<cobranca>#<tentativa>`: o evento de outra tentativa, ou outro numero, nao manda nada."""
        self.assertTrue(
            handlers.e_a_cobranca_do_evento(
                __import__("kamba_agr.eventos.envelope", fromlist=["ler_envelope"]).ler_envelope(
                    envelope_manual(f"{COBRANCA}#2")
                ),
                leitura_manual(tentativa=2),
            )
        )
        casos = {
            "evento da tentativa anterior": (leitura_manual(tentativa=2), envelope_manual(f"{COBRANCA}#1")),
            "referencia de outra cobranca": (leitura_manual(), envelope_manual("999000123")),
            "o id sozinho": (leitura_manual(), envelope_manual(COBRANCA)),
        }
        for nome, (resposta, envelope) in casos.items():
            with self.subTest(caso=nome):
                desfecho, outbound, servidor = self.entregar(resposta, envelope)
                self.assertEqual(desfecho.desfecho, "aplicado")
                self.assertEqual(outbound.chamadas, [])
                self.assertEqual(servidor.dlq, [])

    def test_a_manual_que_ainda_nao_transitou_adia(self) -> None:
        servidor = com_conversa()
        consumidor = monta(servidor, encomendas=EncomendaFixa(leitura_manual(estado="criada")))
        with self.assertRaises(EntregaPorRepetir) as adiada:
            asyncio.run(consumidor.entregar(corpo(envelope_manual())))
        self.assertEqual(adiada.exception.codigo, "adiado")

    def test_com_a_janela_fechada_as_instrucoes_nao_saem_e_vao_a_dlq_por_sem_template(self) -> None:
        import datetime

        from kamba_agr.eventos.notificacao import Notificacao
        from kamba_agr.eventos.pela_resposta import NotificacaoPelaResposta
        from test_pela_resposta import AGORA, Base, Ligacao
        from test_pela_resposta import CONTACTO as CONTACTO_PR, CONVERSA as CONVERSA_PR, TENANT as TENANT_PR

        texto = handlers.texto_das_instrucoes(leitura_manual().cobranca, NUMERO_PUBLICO)
        for janela, expira, esperado, gravadas in (
            ("aberta", AGORA + datetime.timedelta(hours=3), "livre", 1),
            ("fechada", AGORA - datetime.timedelta(hours=1), "sem_template", 0),
            ("nunca aberta", None, "sem_template", 0),
        ):
            with self.subTest(janela=janela):
                base = Base(expira)
                porta = NotificacaoPelaResposta(lambda base=base: Ligacao(base), relogio=lambda: AGORA)
                notificacao = Notificacao(
                    contact_id=CONTACTO_PR,
                    conversation_id=CONVERSA_PR,
                    texto=texto,
                    template=handlers.template_do_evento("payment.reference_issued"),
                    so_na_janela=True,
                )
                self.assertEqual(porta.notificar(tenant_id=TENANT_PR, notificacao=notificacao, chave="k"), esperado)
                self.assertEqual(len(base.respostas), gravadas)
        # No consumo, o `sem_template` e a DLQ com esse motivo, reprocessavel.
        desfecho, _, servidor = self.entregar(leitura_manual(), outbound=OutboundEspiao("sem_template"))
        self.assertEqual(desfecho.desfecho, "para_dlq")
        self.assertEqual(len(servidor.dlq), 1)


class SaidaPelaOrdem(OutboundEspiao):
    """O telemovel do cliente: a ordem por que as mensagens lhe chegam."""

    def __init__(self) -> None:
        super().__init__()
        self.chegadas: list[str] = []

    def notificar(self, *, tenant_id: str, notificacao, chave: str) -> str:
        self.chegadas.append("pagamento")
        return super().notificar(tenant_id=tenant_id, notificacao=notificacao, chave=chave)


class TestPagamentoDepoisDoRegisto(unittest.TestCase):
    """KAM-361, defeito 1: a referencia so sai depois da resposta que registou o pedido.

    Em staging (2026-12-16, 09:43) o «pedido registado» foi emitido primeiro e
    entregue depois da mensagem de pagamento. A resposta por entregar e a
    `resposta_por_entregar` da leitura da conversa (o SQL corre contra a base em
    `db/tests_agr/test_eventos.py`).
    """

    def setUp(self) -> None:
        m.METRICAS.repor()

    def consumidor(self, servidor, saida, resposta=None, ligada=True):
        return monta(
            servidor,
            encomendas=EncomendaFixa(resposta or leitura_manual()),
            outbound=saida,
            pagamento_depois_do_registo=ligada,
        )

    def test_o_registo_chega_antes_do_pagamento(self) -> None:
        """A ordem do telemovel: vermelho se a referencia sair com o registo por entregar."""
        for nome, resposta, envelope in (
            ("manual", leitura_manual(), envelope_manual()),
            ("referencia", leitura(), envelope_da_referencia()),
        ):
            with self.subTest(cobranca=nome):
                servidor = com_conversa()
                servidor.conversas[0].resposta_por_entregar = True
                saida = SaidaPelaOrdem()
                consumidor = self.consumidor(servidor, saida, resposta)
                with self.assertRaises(EntregaPorRepetir) as adiada:
                    asyncio.run(consumidor.entregar(corpo(envelope)))
                self.assertEqual(adiada.exception.codigo, "adiado")
                self.assertEqual(servidor.consumidos, {}, "adiar nao marca o evento")
                # O `outbound` entrega o registo; a volta seguinte da escada manda o pagamento.
                saida.chegadas.append("registo")
                servidor.conversas[0].resposta_por_entregar = False
                desfecho = asyncio.run(consumidor.entregar(corpo(envelope, tentativas=2)))
                self.assertEqual(desfecho.desfecho, "aplicado")
                self.assertEqual(saida.chegadas, ["registo", "pagamento"])

    def test_a_espera_e_a_escada_e_nao_um_sleep(self) -> None:
        servidor = com_conversa()
        servidor.conversas[0].resposta_por_entregar = True
        consumidor = self.consumidor(servidor, SaidaPelaOrdem())
        # Os degraus da escada, e a volta dos 12 s que o KAM-680 pos entre os 6 e os 36.
        for tentativas, atraso_ms in ((1, 1_000), (2, 5_000), (3, 6_000)):
            with self.subTest(tentativas=tentativas):
                with self.assertRaises(EntregaPorRepetir) as adiada:
                    asyncio.run(consumidor.entregar(corpo(envelope_manual(), tentativas=tentativas)))
                self.assertEqual(adiada.exception.atraso_ms, atraso_ms)

    def test_o_tecto_larga_a_espera_antes_de_a_escada_acabar_na_dlq(self) -> None:
        """Com o tecto no SQL, a tentativa que chega depois dele ja nao ve o registo por entregar."""
        decorrido = 0
        for tentativas in range(1, TENTATIVAS - 1):
            decorrido += atraso_da_tentativa_do_consumidor(tentativas)
        self.assertLess(TECTO_DA_ESPERA_S * 1_000, decorrido)

    def test_sem_a_flag_o_pagamento_nao_espera(self) -> None:
        servidor = com_conversa()
        servidor.conversas[0].resposta_por_entregar = True
        saida = SaidaPelaOrdem()
        desfecho = asyncio.run(
            self.consumidor(servidor, saida, ligada=False).entregar(corpo(envelope_manual()))
        )
        self.assertEqual(desfecho.desfecho, "aplicado")
        self.assertEqual(saida.chegadas, ["pagamento"])

    def test_sem_resposta_por_entregar_o_pagamento_sai_logo(self) -> None:
        servidor = com_conversa()
        saida = SaidaPelaOrdem()
        desfecho = asyncio.run(self.consumidor(servidor, saida).entregar(corpo(envelope_manual())))
        self.assertEqual(desfecho.desfecho, "aplicado")
        self.assertEqual(saida.chegadas, ["pagamento"])

    def test_o_duplicado_nao_espera(self) -> None:
        """Achado 4 da revisao: a referencia ja aplicada deixa a sua resposta por entregar.

        A espera corria antes da marca e o duplicado saia `adiado` (e, na ultima
        tentativa, para a DLQ). Agora o duplicado sai `duplicado`, sem segundo envio.
        """
        servidor = com_conversa()
        saida = SaidaPelaOrdem()
        consumidor = self.consumidor(servidor, saida)
        primeiro = asyncio.run(consumidor.entregar(corpo(envelope_manual())))
        servidor.conversas[0].resposta_por_entregar = True
        segundo = asyncio.run(consumidor.entregar(corpo(envelope_manual(), tentativas=TENTATIVAS)))
        self.assertEqual((primeiro.desfecho, segundo.desfecho), ("aplicado", "duplicado"))
        self.assertEqual(saida.chegadas, ["pagamento"])

    def test_os_outros_eventos_nao_esperam(self) -> None:
        """So a referencia espera: o aviso de paga nao vem colado a uma resposta do turno."""
        servidor = com_conversa()
        servidor.conversas[0].resposta_por_entregar = True
        saida = SaidaPelaOrdem()
        desfecho = asyncio.run(
            self.consumidor(servidor, saida, leitura("paga")).entregar(corpo(envelope_de_paga()))
        )
        self.assertEqual(desfecho.desfecho, "aplicado")
        self.assertEqual(len(saida.chamadas), 1)


if __name__ == "__main__":
    unittest.main()
