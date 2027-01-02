"""KAM-403: o pagamento recusado, em parte ou sem resposta da loja, na conversa.

O que a base decide esta em `db/tests_pagamentos/test_incompletos.py`, e o que o COM diz em
`services/com/tests/`. Aqui: o que o dono pode escrever, o aviso que o cliente recebe, e o que cada
botao faz.
"""

from __future__ import annotations

import asyncio
import unittest
import uuid
from dataclasses import replace
from typing import Any
from unittest import mock

import test_avisos_guardados as guardados
import test_pagamento_manual as do_dono
from kamba_agr import pagamento_por_concluir as pc
from kamba_agr.encomendas_abertas import EncomendasAbertas
from kamba_agr.escolhas import Aberta
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.meios_da_encomenda import MeioPorMudar, MeiosDaEncomenda, MeiosPeloCom
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import pagamentos_incompletos as pi
from kamba_agr.tls.pagamento_manual import DECLARADO
from kamba_agr.validador import render
from kamba_agr.verticais.vendedor import textos
from test_consulta_da_encomenda import CONTACTO, TENANT, A, Conversa, Tools, aberta
from test_pagamento_manual import NUMERO, OUTRO_NUMERO, PortaEmMemoria, _pendente
from test_referencia_ao_cliente import (
    NUMERO_PUBLICO,
    ORDEM,
    RESPOSTA,
    EncomendaFixa,
    OutboundEspiao,
    com_conversa,
    corpo,
    envelope_cru,
    monta,
)

#: Muito depois de qualquer relogio de ensaio, e um dia que ja passou.
AMANHA, ONTEM = "2099-12-25T10:00:00.000Z", "2020-01-01T10:00:00.000Z"


def pagamento(situacao: str, recebido: int = 0, falta: int = 2_450_000, ate: str = AMANHA) -> dict[str, str]:
    """O `pagamento` como o COM o manda: os `bigint` em cadeia."""
    return {
        "situacao": situacao, "recebidoMinor": str(recebido), "faltaMinor": str(falta), "tentarAte": ate,
    }


class TestARecusaDoDono(unittest.TestCase):
    def test_o_que_e_uma_recusa(self) -> None:
        for frase, numero in (
            ("não recebi", None), ("Nao recebi nada.", None), ("não entrou", None),
            ("eu não recebi o pagamento", None), (f"{NUMERO} não recebi", NUMERO),
            (f"pedido {NUMERO.lower()}: não recebi!", NUMERO), (f"não recebi o pagamento do pedido {NUMERO}", NUMERO),
            ("não recebi dinheiro nenhum", None), ("não recebi nenhum pagamento", None), ("não, não recebi", None),
            ("não recebi a transferência", None), ("não recebi, obrigado", None), (f"o {NUMERO} não recebi", NUMERO),
            (f"pedido n.º {NUMERO} não recebi", NUMERO), (f"<{NUMERO}> não recebi", NUMERO),
        ):
            with self.subTest(frase):
                self.assertEqual(pi.ler_recusa(frase), pi.Recusa(numero))

    def test_o_que_nao_e(self) -> None:
        for frase in (
            "ainda não recebi", "recebi", f"não recebi 25000 do pedido {NUMERO}", "não recebi a camisa",
            f"{NUMERO} não recebi {OUTRO_NUMERO}", "não recebi?? mas já vou ver", "",
        ):
            with self.subTest(frase):
                self.assertIsNone(pi.ler_recusa(frase))


class PortaIncompleta(PortaEmMemoria):
    """A porta com a flag: o que se recusou, e se a base aceitou."""

    def __init__(self, *args: Any, aceita: bool = True, incompletos: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.incompletos = incompletos
        self.aceita = aceita
        self.recusas: list[tuple] = []
        self.estado: str | None = "emitida"
        self.parte: tuple[int, int] | None = None

    async def recusar(self, *pedido: str) -> bool:
        self.recusas.append(pedido)
        return self.aceita

    async def confirmar(self, *args: Any) -> pm.Confirmacao:
        return replace(await super().confirmar(*args), incompletos=self.incompletos, estado=self.estado, parte=self.parte)


class TestODonoNaConversa(unittest.TestCase):
    _turno = do_dono.TestODonoConfirma._turno

    def test_nao_recebi_recusa_a_unica_pendente(self) -> None:
        pendente = _pendente()
        porta = PortaIncompleta([pendente])
        final, texto = self._turno(porta, "não recebi")
        self.assertEqual(final["intent"], "confirmar_pagamento")
        self.assertEqual(
            porta.recusas, [(final["tenant_id"], final["contact_id"], pendente.charge_id, final["turn_id"])]
        )
        self.assertEqual(texto, pi.RECUSADO.format(numero_publico=NUMERO))
        self.assertEqual(porta.confirmacoes, [])

    def test_com_duas_pede_o_numero_e_com_ele_recusa_essa(self) -> None:
        outra = _pendente(OUTRO_NUMERO)
        porta = PortaIncompleta([_pendente(), outra])
        self.assertEqual(self._turno(porta, "não recebi")[1], pi.QUAL_RECUSA)
        self.assertEqual(porta.recusas, [])
        self._turno(porta, f"{OUTRO_NUMERO} não recebi")
        self.assertEqual([r[2] for r in porta.recusas], [outra.charge_id])

    def test_o_que_a_base_nao_deixa_recusar_diz_se(self) -> None:
        porta = PortaIncompleta([_pendente()], aceita=False)
        self.assertEqual(self._turno(porta, "não recebi")[1], pi.NADA_A_RECUSAR.format(numero_publico=NUMERO))

    def test_sem_a_flag_nao_recebi_nao_recusa(self) -> None:
        porta = PortaIncompleta([_pendente()], incompletos=False)
        self._turno(porta, "não recebi")
        self.assertEqual(porta.recusas, [])

    def test_quem_so_diz_que_viu_ouve_tambem_como_dizer_que_nao(self) -> None:
        for incompletos in (True, False):
            texto = self._turno(PortaIncompleta([_pendente()], incompletos=incompletos), "confirmo o pagamento")[1]
            self.assertIs(pi.OU_NAO_RECEBEU in texto, incompletos)

    def test_o_que_o_dono_ouve_de_cada_valor(self) -> None:
        for decisao, motivo, estado, modelo in (
            ("parcial", None, "emitida", pi.PARTE),
            ("rejeita", "valor_nao_bate", "pendente_confirmacao", pi.VALOR_NAO_BATE),
            ("rejeita", "valor_acima_do_dobro", "emitida", pi.VALOR_ACIMA),
            ("rejeita", "valor_nao_bate", "expirada", pi.VALOR_NAO_BATE_FORA_DO_PRAZO),
            ("rejeita", "fora_do_prazo", "expirada", pi.FORA_DO_PRAZO),
        ):
            with self.subTest(decisao=decisao, motivo=motivo, estado=estado):
                porta = PortaIncompleta([_pendente()], decisao=decisao, motivo=motivo)
                porta.estado = estado
                texto = self._turno(porta, "24 000")[1]
                self.assertEqual(texto, modelo.format(numero_publico=NUMERO))
                self.assertNotIn("24", texto.replace(NUMERO, ""))

    def test_de_uma_parte_ouve_o_que_registou_e_a_soma_e_nunca_o_que_falta(self) -> None:
        porta = PortaIncompleta([_pendente()], decisao="parcial", motivo=None)
        porta.parte = (300_000, 500_050)
        texto = self._turno(porta, "3 000")[1]
        self.assertIn("Registei 3 000 Kz do pagamento do pedido " + NUMERO, texto)
        self.assertIn("Ao todo já recebeu 5 000,50 Kz, e o pedido ainda não está pago", texto)


class TestALeitura(unittest.TestCase):
    def ler(self, corpo: Any, *, incompletos: bool = True, **mais: Any) -> enc.LeituraDaEncomenda:
        return enc.ler_resposta({**RESPOSTA, "pagamento": corpo, **mais}, ORDEM, incompletos=incompletos)

    def test_a_cobranca_passa_a_ser_a_do_que_falta(self) -> None:
        lida = self.ler(pagamento("parcial", 1_000_000, 1_450_000))
        self.assertEqual((lida.cobranca.valor_minor, lida.cobranca.valida_ate), (1_450_000, AMANHA))
        lida = self.ler(pagamento("em_processamento", ate=AMANHA))
        self.assertEqual(lida.cobranca.valida_ate, RESPOSTA["cobranca"]["validaAte"])

    def test_sem_a_flag_nem_se_ve(self) -> None:
        lida = self.ler(pagamento("parcial", 1_000_000, 1_450_000), incompletos=False)
        self.assertIsNone(lida.pagamento)
        self.assertEqual(lida.cobranca.valor_minor, 2_450_000)

    def test_o_que_nao_se_percebe_nao_se_diz(self) -> None:
        bom = pagamento("recusado")
        for mau in (
            None, "x", {**bom, "faltaMinor": 5}, {**bom, "recebidoMinor": "-1"}, {**bom, "situacao": None},
            {**bom, "tentarAte": "amanhã"}, {**bom, "tentarAte": "2026-12-25T10:00:00"},
        ):
            with self.subTest(mau):
                self.assertIsNone(pc.ler(mau))

    def test_na_lista_o_dia_a_mais_conta_e_o_que_ja_passou_nao(self) -> None:
        def lida(corpo: Any, incompletos: bool = True) -> Any:
            linha = {
                "contactId": CONTACTO, "orderId": "o", "numeroPublico": NUMERO, "estado": "aguarda_pagamento",
                "totalMinor": "1", "currency": "AOA", "cobrancaVencida": True, "pagamento": corpo,
            }
            com = mock.Mock(chamar=mock.Mock(return_value={"itens": [linha]}))
            [uma] = EncomendasAbertas(com, incompletos=incompletos).ler(
                tenant_id=TENANT, contact_id=CONTACTO, turn_id="t"
            )
            return uma

        self.assertFalse(lida(pagamento("recusado")).cobranca_vencida)
        for corpo in (pagamento("recusado", ate=ONTEM), pagamento("em_processamento"), None):
            self.assertTrue(lida(corpo).cobranca_vencida)
        sem = lida(pagamento("recusado"), incompletos=False)
        self.assertEqual((sem.cobranca_vencida, sem.pagamento), (True, None))


class TestOAviso(unittest.TestCase):
    """O `payment.not_completed` pelo consumo inteiro."""

    def entregar(
        self, desfecho: str, corpo_do_com: Any, *, estado: str = "aguarda_pagamento",
        outro: Any = None, incompletos: bool = True, tipo: str = "payment.not_completed", **portas: Any,
    ) -> Any:
        lida = enc.ler_resposta(
            {**RESPOSTA, "estado": estado, "pagamento": corpo_do_com}, ORDEM, incompletos=incompletos
        )
        outbound = OutboundEspiao()
        self.meios = mock.Mock(return_value=True) if outro is None else outro
        consumidor = monta(
            com_conversa(), encomendas=EncomendaFixa(lida), outbound=outbound, incompletos=incompletos,
            ha_outro_meio=self.meios, **portas,
        )
        payload = {"order_id": ORDEM, "desfecho": desfecho}
        dado = asyncio.run(consumidor.entregar(corpo(envelope_cru(tipo=tipo, payload=payload))))
        self.assertEqual(dado.desfecho, "aplicado")
        return outbound.chamadas[0]["notificacao"] if outbound.chamadas else None

    def botoes(self, aviso: Any) -> list[tuple[str, str]]:
        botoes, lista = aviso.accao()
        self.assertEqual(lista, ())
        return [(b["id"], b["titulo"]) for b in botoes]

    def test_o_recusado_diz_o_motivo_e_deixa_tentar_outra_vez(self) -> None:
        aviso = self.entregar("recusado", pagamento("recusado"))
        self.assertIn(f"não recebeu o pagamento do pedido {NUMERO_PUBLICO}", aviso.texto)
        self.assertIn("até 25/12/2099 às 11h00", aviso.texto)
        self.assertEqual(
            self.botoes(aviso),
            [
                (f"tentar:{NUMERO_PUBLICO}", "Tentar outra vez"), (f"outro:{NUMERO_PUBLICO}", "Outro meio"),
                ("falar_com_humano", "Falar com um colega"),
            ],
        )
        self.assertTrue(aviso.so_na_janela)

    def test_loja_com_um_so_meio_nao_oferece_outro(self) -> None:
        aviso = self.entregar("recusado", pagamento("recusado"), outro=mock.Mock(return_value=False))
        self.assertEqual([i for i, _ in self.botoes(aviso)], [f"tentar:{NUMERO_PUBLICO}", "falar_com_humano"])

    def test_o_parcial_diz_o_recebido_e_o_que_falta_e_nao_muda_de_meio(self) -> None:
        aviso = self.entregar("parcial", pagamento("parcial", 1_000_000, 1_450_000))
        self.assertIn("Valor recebido: 10 000 Kz\nValor em falta: 14 500 Kz", aviso.texto)
        self.assertEqual(
            self.botoes(aviso),
            [(f"resto:{NUMERO_PUBLICO}", "Pagar o que falta"), ("falar_com_humano", "Falar com um colega")],
        )
        self.meios.assert_not_called()

    def test_recusado_o_resto_continua_a_dizer_o_que_ja_se_recebeu(self) -> None:
        aviso = self.entregar("recusado", pagamento("recusado", 1_000_000, 1_450_000))
        self.assertIn("A loja já tinha recebido 10 000 Kz. Faltam 14 500 Kz.", aviso.texto)
        self.assertEqual([i for i, _ in self.botoes(aviso)], [f"resto:{NUMERO_PUBLICO}", "falar_com_humano"])

    def test_sem_resposta_diz_para_nao_pagar_outra_vez(self) -> None:
        aviso = self.entregar("sem_resposta", pagamento("sem_resposta"))
        self.assertIn("não pague outra vez", aviso.texto)
        self.assertEqual(
            self.botoes(aviso)[:2],
            [(f"pago:{NUMERO_PUBLICO}", "Já paguei"), (f"tentar:{NUMERO_PUBLICO}", "Tentar outra vez")],
        )

    def test_um_aviso_que_ja_nao_e_verdade_nao_sai(self) -> None:
        for nome, corpo_do_com, mais in (
            ("disse outra vez que pagou", pagamento("em_verificacao"), {}),
            ("ja pago", None, {"estado": "paga"}),
            ("expirou", pagamento("expirado"), {"estado": "expirada"}),
            ("outra situacao", pagamento("parcial", 1, 1), {}),
            ("o prazo passou", pagamento("recusado", ate=ONTEM), {}),
            ("flag desligada", pagamento("recusado"), {"incompletos": False}),
        ):
            with self.subTest(nome):
                self.assertIsNone(self.entregar("recusado", corpo_do_com, **mais))

    def test_o_outro_meio_pelo_com(self) -> None:
        porta = MeiosPeloCom(None)
        lida = enc.ler_resposta(RESPOSTA, ORDEM)
        for resposta, esperado in (
            (MeiosDaEncomenda("X", "transferencia", ("transferencia", "numerario_loja"), False), True),
            (MeiosDaEncomenda("X", "transferencia", ("transferencia",), False), False),
            (MeioPorMudar("x"), False),
        ):
            with mock.patch.object(MeiosPeloCom, "pedir", side_effect=[resposta]):
                self.assertIs(porta.ha_outro(TENANT, lida), esperado)


class Meios:
    def __init__(self, *meios: str) -> None:
        self.meios = meios

    def pedir(self, *, meio: str | None = None, **_: Any) -> MeiosDaEncomenda:
        return MeiosDaEncomenda(A.numero_publico, "transferencia", self.meios, mudou=False)


class TestOExpirado(guardados.ComGuardados):
    """O dinheiro de um pedido que expirou diz-se, tambem quando varios saem juntos (KAM-477)."""

    flags = {"incompletos": True}

    def setUp(self) -> None:
        super().setUp()
        self.encomendas = guardados.PorPedido()

    def expira(self, numero: str, recebido: int = 0) -> None:
        ordem = str(uuid.uuid4())
        lida = enc.ler_resposta(
            {**RESPOSTA, "estado": "expirada", "pagamento": pagamento("expirado", recebido, 1_450_000)},
            ORDEM, incompletos=True,
        )
        self.encomendas.lidas[ordem] = replace(lida, order_id=ordem, numero_publico=numero)
        guardado = self.aviso(guardados.simples("order.expired", expira_at="2026-10-26T07:00:00Z", order_id=ordem))
        self.assertEqual(guardado, "guardado")

    def sair(self) -> list[Any]:
        self.passam(guardados.g.ESPERA_PARA_JUNTAR_S)
        self.ficou_por_dar()
        return [c["notificacao"] for c in self.outbound.chamadas]

    def test_com_uma_parte_recebida_diz_que_se_devolve(self) -> None:
        self.revisao = True
        self.expira(NUMERO_PUBLICO, 1_000_000)
        [aviso] = self.sair()
        self.assertEqual(
            aviso.texto,
            f"{handlers.TEXTO_DO_EXPIRADO}\n\n{pc.TEXTO_DO_RECEBIDO_DO_EXPIRADO.format(recebido='10 000 Kz')}",
        )
        self.assertEqual([b["id"] for b in aviso.accao()[0]], [f"refazer:{NUMERO_PUBLICO}"])

    def test_sem_nada_recebido_pergunta_a_quem_ja_pagou(self) -> None:
        # O botao e o texto novo sao da `KAMBA_REVISAO_DA_ENCOMENDA`, e nao desta flag.
        for revisao, texto, botoes in (
            (True, handlers.TEXTO_DO_EXPIRADO, [f"refazer:{NUMERO_PUBLICO}"]),
            (False, handlers.TEXTOS[("vendedor", "order.expired")], []),
        ):
            with self.subTest(revisao=revisao):
                self.revisao = revisao
                self.expira(NUMERO_PUBLICO)
                aviso = self.sair()[-1]
                self.assertEqual(aviso.texto, f"{texto}\n\n{pc.TEXTO_DE_QUEM_JA_PAGOU}")
                self.assertEqual([b["id"] for b in aviso.accao()[0]], botoes)

    def test_o_que_tem_dinheiro_recebido_sai_sozinho_e_os_outros_juntos(self) -> None:
        self.expira("PEDIDO0")
        self.expira("PEDIDO1", 1_000_000)
        self.expira("PEDIDO2")
        textos_dos_avisos = [a.texto for a in self.sair()]
        self.assertEqual(len(textos_dos_avisos), 2)
        [junto] = [t for t in textos_dos_avisos if t.startswith(guardados.g.TEXTO_DOS_EXPIRADOS)]
        [com_dinheiro] = [t for t in textos_dos_avisos if t != junto]
        self.assertIn("- PEDIDO0\n- PEDIDO2\n", junto)
        self.assertNotIn("PEDIDO1", junto)
        self.assertTrue(junto.endswith(pc.TEXTO_DE_QUEM_JA_PAGOU))
        self.assertIn("10 000 Kz", com_dinheiro)


class TestComAConversaNumColega(guardados.ComGuardados):
    """KAM-475: o aviso espera pela volta, e o do pedido a preparar nao o cala."""

    flags = {"incompletos": True, "ha_outro_meio": lambda _tenant, _encomenda: True}

    def lida(self, situacao: str, *valores: int, preparacao: str | None = None) -> Any:
        lida = enc.ler_resposta({**RESPOSTA, "pagamento": pagamento(situacao, *valores)}, ORDEM, incompletos=True)
        if preparacao is None:
            return lida
        return replace(lida, preparacao=guardados.lida(estado=preparacao).preparacao)

    def nao_fechou(self, desfecho: str, lida: Any) -> str:
        return self.aviso(guardados.simples("payment.not_completed", desfecho=desfecho), lida)

    def setUp(self) -> None:
        self.comecar(modo="humano")

    def test_o_colega_tem_a_nota_e_na_volta_o_cliente_tem_o_aviso_com_os_botoes(self) -> None:
        self.nao_fechou("recusado", self.lida("recusado"))
        self.ficou_por_dar()
        [nota] = self.nota.textos
        self.assertIn("«Tentar outra vez», «Outro meio»", nota)
        self.assertEqual(self.textos, [])
        self.passa_a("bot")
        [saiu] = self.textos
        self.assertIn(f"não recebeu o pagamento do pedido {NUMERO_PUBLICO}", saiu)

    def test_o_que_falta_sai_mesmo_com_o_pedido_a_preparar(self) -> None:
        lida = self.lida("parcial", 1_000_000, 1_450_000, preparacao="em_preparacao")
        self.nao_fechou("parcial", lida)
        self.aviso(guardados.passo("em_preparacao"), lida)
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)
        self.assertEqual(sum("Valor em falta: 14 500 Kz" in t for t in self.textos), 1)

    def test_pago_entretanto_o_aviso_cala_se(self) -> None:
        self.nao_fechou("recusado", self.lida("recusado"))
        self.encomendas.resposta = guardados.leitura("paga")
        self.passa_a("bot")
        self.assertEqual((self.textos, self.linhas), ([], [("calado", "ja_nao_e_verdade")]))


class ForaDoPrazo(Tools):
    async def invoke(self, ctx: Any, nome: str, argumentos: dict[str, Any], **mais: Any) -> Any:
        dado = await super().invoke(ctx, nome, argumentos, **mais)
        if nome != "declarar_pagamento":
            return dado
        return replace(dado, data={**dado.data, "order_id": A.order_id, "numero_publico": A.numero_publico})


class TestOClienteNaConversa(unittest.TestCase):
    PERGUNTA = "como está a minha encomenda?"

    def conversa(self, situacao: str, *numeros: int, meios: Meios | None = None, **extra: Any) -> Conversa:
        por_concluir = pc.ler(pagamento(situacao, *numeros))
        lida = enc.ler_resposta(
            {
                **RESPOSTA, "contactId": CONTACTO, "numeroPublico": A.numero_publico, "orderId": A.order_id,
                "pagamento": pagamento(situacao, *numeros),
                "cobranca": {
                    **RESPOSTA["cobranca"], "provider": "manual", "referencia": None, "entidade": None,
                    "instrucoes": "Transfira para a conta da loja.",
                },
            },
            A.order_id,
            incompletos=True,
        )
        return Conversa(
            replace(A, pagamento=por_concluir), cobranca=lida, meios=meios is not None,
            meios_da_encomenda=meios, **extra,
        )

    def test_enquanto_se_espera_diz_que_esta_em_processamento_com_a_referencia(self) -> None:
        """R-165."""
        for situacao, estado in (("em_processamento", "aguarda_pagamento"), ("em_verificacao", "aguarda_pagamento"),
                                 ("em_verificacao", "pendente_confirmacao")):
            with self.subTest(situacao=situacao, estado=estado):
                c = Conversa(replace(A, estado=estado, pagamento=pc.ler(pagamento(situacao))))
                c.diz(self.PERGUNTA)
                self.assertIn(f"Pedido {A.numero_publico}\n{pc.TEXTOS_EM_CURSO[situacao]}", c.ecra)
                self.assertIn("em processamento", c.ecra)
                # A espera da loja nao se oferece pagar: o texto diz que nao e preciso.
                pagar = (f"pagar:{A.numero_publico}",) if situacao == "em_processamento" else ()
                self.assertEqual(c.botoes, (*pagar, "falar_com_humano"))

    def test_um_botao_de_pagar_antigo_a_espera_da_loja_diz_que_se_espera(self) -> None:
        for botao in ("pagar", "tentar", "resto"):
            with self.subTest(botao):
                c = self.conversa("em_verificacao")
                c.toca(f"{botao}:{A.numero_publico}")
                self.assertIn(pc.TEXTOS_EM_CURSO["em_verificacao"], c.ecra)

    def test_recusado_o_resto_mostra_o_que_ja_se_recebeu(self) -> None:
        c = self.conversa("recusado", 1_000_000, 1_450_000)
        c.diz(self.PERGUNTA)
        self.assertIn("Valor recebido: 10 000 Kz\nValor em falta: 14 500 Kz", c.ecra)
        self.assertEqual(c.botoes, (f"resto:{A.numero_publico}", "falar_com_humano"))

    def test_a_espera_da_loja_diz_o_recebido_e_o_que_esta_por_confirmar(self) -> None:
        """KAM-510: a 26/12, as 22:02 UTC, com 2 500 de 7 500 recebidos, so se dizia o total."""
        partes = "Total: 24 500 Kz\nValor recebido: 10 000 Kz\n"
        c = self.conversa("em_verificacao", 1_000_000, 1_450_000)
        c.diz(self.PERGUNTA)
        self.assertIn(partes + "Valor por confirmar: 14 500 Kz", c.ecra)
        self.assertNotIn("em falta", c.ecra)
        # Quem acabou de dizer que pagou nao ouve que falta.
        c = self.conversa("parcial", 1_000_000, 1_450_000)
        c.diz("já paguei")
        self.assertIn(partes + "Valor por confirmar: 14 500 Kz", c.ecra)
        # Nem quem o disse e ainda nao teve resposta da loja: o texto diz-lhe que nao pague outra vez.
        c = self.conversa("sem_resposta", 1_000_000, 1_450_000)
        c.diz(self.PERGUNTA)
        self.assertIn(partes + "Valor por confirmar: 14 500 Kz", c.ecra)
        # Com o prazo passado ja nao se paga: fica so o recebido.
        c = Conversa(replace(A, cobranca_vencida=True, pagamento=pc.ler(pagamento("parcial", 1_000_000, 1_450_000, ONTEM))))
        c.diz(self.PERGUNTA)
        self.assertIn(partes + textos.TEXTOS_DA_CONSULTA["prazo_passou"], c.ecra)

    def test_cada_situacao_diz_se_com_os_botoes_dela(self) -> None:
        n = A.numero_publico
        for situacao, numeros, botoes in (
            ("recusado", (), (f"tentar:{n}", f"outro:{n}", "falar_com_humano")),
            ("sem_resposta", (), (f"pago:{n}", f"tentar:{n}", "falar_com_humano")),
            ("parcial", (1_000_000, 1_450_000), (f"resto:{n}", "falar_com_humano")),
        ):
            with self.subTest(situacao):
                c = self.conversa(situacao, *numeros, meios=Meios("transferencia", "numerario_loja"))
                c.diz(self.PERGUNTA)
                self.assertIn(pc.TEXTOS_NA_CONSULTA[situacao], c.ecra)
                self.assertEqual(c.botoes, botoes)
        self.assertIn("Total: 24 500 Kz\nValor recebido: 10 000 Kz\nValor em falta: 14 500 Kz", c.ecra)

    def test_com_um_so_meio_nao_ha_outro(self) -> None:
        c = self.conversa("recusado", meios=Meios("transferencia"))
        c.diz(self.PERGUNTA)
        self.assertEqual(c.botoes, (f"tentar:{A.numero_publico}", "falar_com_humano"))

    def test_tentar_outra_vez_da_os_dados_com_o_que_falta_e_o_prazo_novo(self) -> None:
        for botao, situacao, numeros, valor in (
            ("tentar", "recusado", (), "24 500 Kz"),
            ("resto", "parcial", (1_000_000, 1_450_000), "14 500 Kz"),
        ):
            with self.subTest(botao):
                c = self.conversa(situacao, *numeros)
                c.toca(f"{botao}:{A.numero_publico}")
                self.assertIn("Transfira para a conta da loja.", c.ecra)
                self.assertIn(f"Valor a transferir: {valor}\nPode pagar até: 25/12/2099 às 11h00", c.ecra)

    def test_escrever_o_botao_vale_pelo_toque(self) -> None:
        c = self.conversa("recusado", meios=Meios("transferencia", "numerario_loja"), tradutor=True, jornada=True)
        c.diz(self.PERGUNTA)
        c.diz("tentar outra vez")
        self.assertIn("Valor a transferir: 24 500 Kz", c.ecra)

    def test_o_outro_meio_pergunta_qual(self) -> None:
        c = self.conversa("recusado", meios=Meios("transferencia", "numerario_loja", "multicaixa_express"))
        c.toca(f"outro:{A.numero_publico}")
        self.assertIn(textos.TEXTOS_DOS_MEIOS["mudar_para"], c.ecra)
        ids = [b["id"] for b in (*c.botoes, *c.lista)]
        self.assertEqual(
            ids, [f"forma:numerario_loja:{A.numero_publico}", f"forma:multicaixa_express:{A.numero_publico}"]
        )

    def test_ja_paguei_declara_esse_pedido(self) -> None:
        c = self.conversa("sem_resposta", tools=Tools(DECLARADO))
        c.toca(f"pago:{A.numero_publico}")
        self.assertEqual(c.tools.de("declarar_pagamento"), [{"pedido": A.numero_publico}])

    def test_ja_paguei_num_pedido_que_expirou_nao_manda_comprar_outra_vez(self) -> None:
        n = A.numero_publico

        c = Conversa(tools=ForaDoPrazo(pm.FORA_DO_PRAZO, **{n: "expirada"}), revisao=True, encomendas_expiradas=mock.Mock())
        c.toca(f"pago:{n}")
        self.assertEqual(c.tools.de("declarar_pagamento"), [{"pedido": n}])
        self.assertIn(textos.TEXTOS_DA_CONSULTA["prazo_passou"], c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_ja_paguei_fora_do_prazo_diz_o_que_a_loja_ja_recebeu(self) -> None:
        """KAM-510. So o recebido: o que falta ja nao se paga."""
        vencida = replace(A, cobranca_vencida=True, pagamento=pc.ler(pagamento("parcial", 1_000_000, 1_450_000, ONTEM)))
        c = Conversa(vencida, tools=ForaDoPrazo(pm.FORA_DO_PRAZO))
        c.toca(f"pago:{A.numero_publico}")
        self.assertIn("Valor recebido: 10 000 Kz\n" + textos.TEXTOS_DA_CONSULTA["prazo_passou"], c.ecra)
        self.assertNotIn("14 500", c.ecra)

    def test_um_botao_antigo_de_um_pedido_que_expirou_nao_deixa_pagar(self) -> None:
        """Expirada: sem «Tentar outra vez», e com o «Refazer pedido» do KAM-398."""
        n = A.numero_publico
        for botao in ("tentar", "resto", "outro"):
            with self.subTest(botao):
                c = Conversa(tools=Tools(**{n: "expirada"}), revisao=True, encomendas_expiradas=mock.Mock(),
                             meios=True, meios_da_encomenda=Meios("transferencia"))
                c.toca(f"{botao}:{n}")
                self.assertEqual(c.botoes, (f"refazer:{n}", "falar_com_humano"))

    def test_o_pedido_de_outra_pessoa_nao_se_ve(self) -> None:
        c = self.conversa("recusado")
        c.toca("tentar:3HJKMNPQ")
        self.assertNotIn("Transfira", c.ecra)
        self.assertNotIn("3HJKMNPQ", c.ecra)

    def test_na_lista_o_rotulo_e_o_do_pagamento(self) -> None:
        c = Conversa(replace(A, pagamento=pc.ler(pagamento("parcial", 1, 2))), aberta("12345KZS"))
        c.diz(self.PERGUNTA)
        self.assertEqual(c.lista[0]["descricao"], "Falta pagar uma parte · 24 500 Kz")

    def test_quem_acabou_de_dizer_que_pagou_nao_ouve_que_falta_pagar(self) -> None:
        c = self.conversa("recusado")  # sem a tool, o «paguei» segue a consulta
        c.diz("já paguei")
        self.assertEqual(c.botoes, ("falar_com_humano",))


class TestOsTextos(unittest.TestCase):
    def test_os_rotulos_cabem_e_os_da_lista_nao_tem_algarismos(self) -> None:
        for prefixo in ("tentar:", "resto:", "outro:", "pago:"):
            self.assertLessEqual(len(titulo_do_botao(f"{prefixo}{NUMERO}")), 20)
        for texto in (*pc.TEXTOS_NA_CONSULTA.values(), *pc.TEXTOS_EM_CURSO.values()):
            render.renderizar([{"type": "text", "text": texto}], ())
        for rotulo in pc.ROTULOS_POR_CONCLUIR.values():
            self.assertFalse(any(c.isdigit() for c in rotulo))

    def test_o_rotulo_de_um_total_e_dos_nossos(self) -> None:
        with self.assertRaises(render.BlocoInvalidoError):
            from kamba_agr.tls.erros import Fact

            render.renderizar(
                [{"type": "total", "fact_id": "a", "rotulo": "Desconto"}], (Fact("a", "total", 1, AMANHA),)
            )

    def test_escrever_o_rotulo_escolhe_o_botao(self) -> None:
        from kamba_agr.escolhas import resolver

        opcoes = pc.opcoes(pc.ler(pagamento("recusado")), NUMERO, outro_meio=True)
        [escolhida] = resolver("outro meio", Aberta(opcoes, False), numero_e_posicao=False)
        self.assertEqual(escolhida.id, f"outro:{NUMERO}")
