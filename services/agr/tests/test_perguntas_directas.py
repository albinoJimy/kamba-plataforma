"""KAM-681: «como pago?», «manda o IBAN», «estão abertos agora?» e «entregam no Kilamba?» respondem-se logo."""

from __future__ import annotations

import datetime
import unittest
from types import SimpleNamespace
from dataclasses import replace
from typing import Any

from kamba_agr.meios_da_encomenda import MeioPorMudar, MeiosPeloCom
from kamba_agr.pagamento_por_concluir import PagamentoPorConcluir
from kamba_agr.tls import levantamento
from kamba_agr.verticais.vendedor.assuntos import PAGAR, assunto
from kamba_agr.verticais.vendedor.leitura import intencao_por_regras
from kamba_agr.verticais.vendedor.textos import (
    TEXTOS_DA_ENTRADA,
    TEXTOS_DA_CONSULTA,
    TEXTOS_DA_ENTREGA,
    TEXTOS_DOS_ASSUNTOS,
    TEXTOS_DOS_MEIOS as M,
)

from test_assuntos_do_pedido import _ComLoja, _Moradas
from test_consulta_da_encomenda import A, B, CONTACTO, Conversa, leitura_manual
from test_regras_sem_modelo import REDUZIDO, em_baixo

MANUAL = replace(leitura_manual(), contact_id=CONTACTO)
INSTRUCOES = MANUAL.cobranca.instrucoes
#: O menu e o pedido em conversa so existem com estas.
def _pagamento(situacao: str) -> PagamentoPorConcluir:
    return PagamentoPorConcluir(situacao, 0, 1_500_000, "2099-01-01T00:00:00Z")


OUTROS = TEXTOS_DA_ENTRADA["outros_por_pagar"]
LIGADAS = {f: True for f in ("menu_de_entrada", "jornada", "varias_linhas", "tradutor")}
PEDEM_OS_DADOS = ("como pago?", "manda o IBAN", "me manda o iban por favor", "pra onde transfiro?", "iban?", "quero pagar")
PEDEM_OS_MEIOS = ("aceitam multicaixa?", "que formas de pagamento têm?", "posso pagar com dinheiro?")


class Meios:
    def __init__(self, *meios: str, falha: bool = False) -> None:
        self.meios, self.falha, self.pedidos = meios, falha, []

    def da_loja(self, **pedido: str) -> tuple[str, ...]:
        self.pedidos.append(pedido)
        if self.falha:
            raise MeioPorMudar()
        return self.meios

    def pedir(self, **_: Any) -> Any:
        raise MeioPorMudar()


def com_meios(*meios: str, **mais: Any) -> dict[str, Any]:
    return {"meios": True, "meios_da_encomenda": Meios(*meios, **mais)}


class TestComoSePaga(unittest.TestCase):
    def test_as_frases_que_perguntam_como_se_paga(self) -> None:
        for frase in (*PEDEM_OS_DADOS, *PEDEM_OS_MEIOS, "para onde é que eu mando o dinheiro", "qual é o nib?",
                      "me passa o iban", "pode mandar o iban?", "têm iban?", "manda iban mano", "envia o IBAN, se faz favor", "dá-me o iban",
                      "onde transfiro?", "em que conta deposito?", "como faço a transferência?", "como faço o pagamento?",
                      "dados para transferência", "manda os dados bancários", "manda a referência do pedido", "manda as coordenadas bancárias", "posso pagar na entrega?", "aceitam TPA?",
                      "para onde faço a transferência?", "dá para pagar em dinheiro?", "formas de pagamento"):
            with self.subTest(frase):
                self.assertEqual(assunto(frase), PAGAR)
        for frase in ("para onde envio o comprovativo?", "para onde envio?", "aceitam trocas?", "manda a referência do produto",
                      "aceitam multicaixa de outra cor?", "já fiz a transferência", "quero a referência de preto", "manda a foto", "onde fica o multicaixa?"):
            with self.subTest(frase):
                self.assertNotEqual(assunto(frase), PAGAR)

    def test_com_um_pedido_por_pagar_saem_logo_os_dados_dele(self) -> None:
        for frase in PEDEM_OS_DADOS:
            for modelo, extra in (({}, {}), (em_baixo(), REDUZIDO)):
                with self.subTest(frase, reduzido=bool(extra)):
                    c = Conversa(A, cobranca=MANUAL, **modelo)
                    c.diz(frase, **extra)
                    self.assertIn(INSTRUCOES, c.ecra)
                    self.assertEqual(c.cobrancas.pedidos[0]["order_id"], A.order_id)
                    self.assertEqual(c.tools.de("declarar_pagamento"), [])

    def test_o_que_so_o_modelo_leu_mostra_o_pedido_e_nao_os_dados(self) -> None:
        """Ele pode dizer `pagar` de quem ja mandou o dinheiro, ou de quem acha a conta errada."""
        for frase in ("já mandei o dinheiro ontem", "o iban está errado"):
            with self.subTest(frase):
                c = Conversa(A, cobranca=MANUAL, classificador=lambda _t: "pagar")
                c.diz(frase)
                self.assertNotIn(INSTRUCOES, c.ecra)
                self.assertIn(A.numero_publico, c.ecra)

    def test_o_numero_que_o_cliente_escreve_manda(self) -> None:
        outro = replace(B, numero_publico="8NT4KP2W", estado="paga")  # o do B tem a forma de um valor
        for comeco in ("manda o iban para o", "qual é o iban para", "manda a referência de"):
            frase = f"{comeco} {outro.numero_publico}"
            with self.subTest(frase):
                c = Conversa(A, outro, cobranca=MANUAL)
                c.diz(frase)
                self.assertEqual(c.cobrancas.pedidos, [])
                self.assertIn(outro.numero_publico, c.ecra)
                self.assertNotIn(A.numero_publico, c.ecra)

    def test_o_pedido_em_conversa_que_nao_se_paga_nao_da_os_dados_de_outro(self) -> None:
        c = Conversa(A, replace(B, estado="paga"), cobranca=MANUAL, estado_da_conversa=True, **LIGADAS)
        c.toca(f"enc:{B.numero_publico}")
        c.diz("manda o iban")
        self.assertNotIn(INSTRUCOES, c.ecra)
        self.assertEqual(c.cobrancas.pedidos, [])

    def test_quem_escreveu_leva_as_saidas_do_pedido(self) -> None:
        outro = SimpleNamespace(pedir=lambda **_: SimpleNamespace(outros=("numerario_loja",)))
        portas = {"meios": True, "meios_da_encomenda": outro, "comprovativo_de_transferencia": True}
        for cobranca, primeiro in ((MANUAL, f"paguei:{MANUAL.cobranca.charge_id}"), (None, f"pagar:{A.numero_publico}")):
            with self.subTest(primeiro):
                c = Conversa(A, cobranca=cobranca, **portas)
                c.diz("como pago?")
                self.assertEqual(c.botoes, (primeiro, f"forma:{A.numero_publico}", "falar_com_humano"))

    def test_so_com_pedidos_pagos_diz_os_meios_da_loja(self) -> None:
        c = Conversa(replace(A, estado="paga"), **com_meios("transferencia"))
        c.diz("aceitam multicaixa?")
        self.assertIn("- transferência bancária", c.ecra)

    def test_quem_pergunta_ate_quando_ou_por_outro_meio_ve_o_pedido(self) -> None:
        for frase in ("até quando posso pagar?", "não consigo pagar", "não vou pagar", "não pago", *PEDEM_OS_MEIOS):
            with self.subTest(frase):
                c = Conversa(A, cobranca=MANUAL)
                c.diz(frase)
                self.assertIn(f"Pedido {A.numero_publico}", c.ecra)
                self.assertEqual(c.cobrancas.pedidos, [])

    def test_com_varios_por_pagar_pergunta_qual(self) -> None:
        c = Conversa(A, B, cobranca=MANUAL)
        c.diz("manda o iban")
        self.assertIn(TEXTOS_DA_CONSULTA["escolha_o_pedido"], c.ecra)
        self.assertEqual(c.cobrancas.pedidos, [])

    def test_o_pedido_em_conversa_ganha_aos_outros(self) -> None:
        c = Conversa(A, B, cobranca=MANUAL, estado_da_conversa=True, **LIGADAS)
        c.toca(f"enc:{B.numero_publico}")
        c.diz("manda o iban")
        self.assertEqual([p["order_id"] for p in c.cobrancas.pedidos], [B.order_id])
        self.assertIn(OUTROS, c.ecra)

    def test_so_diz_que_ha_outro_se_ainda_se_paga(self) -> None:
        for outro in (None, replace(B, estado="paga"), replace(B, cobranca_vencida=True)):
            with self.subTest(outro):
                c = Conversa(*filter(None, (A, outro)), cobranca=MANUAL)
                c.diz("manda o iban")
                self.assertIn(INSTRUCOES, c.ecra)
                self.assertNotIn(OUTROS, c.ecra)

    def test_sem_dados_a_dar_mostra_o_pedido(self) -> None:
        """O que a loja ainda nao aceitou, o que passou do prazo, o entregue e o ja pago: nenhum leva um IBAN."""
        for nome, encomenda in {
            "por aceitar": replace(A, aprovacao_ate="2026-12-02T12:00:00.000Z"),
            "prazo passado": replace(A, cobranca_vencida=True),
            "entregue": replace(A, entrega="entregue"),
            "recusado": replace(A, pagamento=_pagamento("recusado")),
            "sem resposta": replace(A, pagamento=_pagamento("sem_resposta")),
            "parcial": replace(A, pagamento=_pagamento("parcial")),
            "em verificacao": replace(A, pagamento=_pagamento("em_verificacao")),
            "paga": replace(A, estado="paga"),
        }.items():
            with self.subTest(nome):
                c = Conversa(encomenda, cobranca=MANUAL)
                c.diz("manda o iban")
                self.assertNotIn(INSTRUCOES, c.ecra)
                self.assertIn(A.numero_publico, c.ecra)

    def test_sem_pedido_diz_como_se_paga_e_nunca_um_iban(self) -> None:
        for frase in (*PEDEM_OS_DADOS, *PEDEM_OS_MEIOS):
            with self.subTest(frase):
                c = Conversa(cobranca=MANUAL, **LIGADAS, **com_meios("transferencia", "numerario_loja"))
                c.diz(frase)
                self.assertTrue(c.ecra.endswith("\n".join(
                    (M["paga_se_com"], "- transferência bancária", "- numerário, na loja", M["os_dados_vem_com_o_pedido"]))), c.ecra)
                self.assertEqual(c.botoes, ("menu:ver", "falar_com_humano"))
                self.assertEqual(c.cobrancas.pedidos, [])

    def test_sem_a_lista_dos_meios_diz_o_resto(self) -> None:
        for portas in ({}, com_meios(falha=True), com_meios()):
            with self.subTest(portas):
                c = Conversa(**portas)
                c.diz("como pago?")
                self.assertIn(M["os_dados_vem_com_o_pedido"], c.ecra)
                self.assertNotIn(M["paga_se_com"], c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_sem_conseguir_ler_os_pedidos_nao_diz_que_nao_ha(self) -> None:
        c = Conversa(A, cobranca=MANUAL, encomendas_abertas=None)
        c.diz("como pago?")
        self.assertNotIn(M["os_dados_vem_com_o_pedido"], c.ecra)

    def test_a_porta_le_os_meios_do_com_e_larga_os_que_nao_conhece(self) -> None:
        class Cliente:
            lido: Any = {"meios": ["transferencia", "cheque"]}

            def chamar(self, rota: str, ctx: Any, corpo: dict[str, Any], _tecto: int) -> Any:
                self.pedido = (rota, ctx.tenant_id, corpo)
                return self.lido

        cliente = Cliente()
        ler = lambda: MeiosPeloCom(cliente).da_loja(tenant_id="t", contact_id="c", turn_id="x")  # noqa: E731
        self.assertEqual(ler(), ("transferencia",))
        self.assertEqual(cliente.pedido, ("/internal/payment-methods", "t", {"contact_id": "c"}))
        for torto in ({}, {"meios": "transferencia"}, None):
            cliente.lido = torto
            with self.assertRaises(MeioPorMudar):
                ler()


class TestEntregas(unittest.TestCase):
    def _pergunta(self, moradas: Any, **portas: Any) -> str:
        c = Conversa(A, tools=_ComLoja(), moradas=moradas, **{"entrega": True, "varias_linhas": True, **portas})
        c.diz("entregam no Kilamba?")
        return c.ecra

    def test_uma_loja_sem_zonas_diz_que_nao_entrega(self) -> None:
        self.assertIn(TEXTOS_DA_ENTREGA["nao_entrega"], self._pergunta(_Moradas()))

    def test_sem_o_saber_nao_o_diz(self) -> None:
        for moradas, portas, frase in (
            (_Moradas(falha=True), {}, TEXTOS_DOS_ASSUNTOS["taxas_por_ler"]),
            (_Moradas(), {"entrega": False}, TEXTOS_DA_ENTREGA["so_levantamento"]),
            (None, {}, TEXTOS_DA_ENTREGA["so_levantamento"]),
            (_Moradas(("Maianga", 150_000)), {}, TEXTOS_DOS_ASSUNTOS["taxas"]),
        ):
            with self.subTest(frase, portas=portas):
                ecra = self._pergunta(moradas, **portas)
                self.assertIn(frase, ecra)
                self.assertNotIn("não faz entregas", ecra)


class TestAbertoAgora(unittest.TestCase):
    """2026-12-02 e uma quarta."""

    SEMANA = ["08:00-12:30,14:00-18:00"] * 5 + ["09:00-13:00", ""]

    def _as(self, dia: int, hora: str, horario: list[str] | None = None, **ponto: Any) -> str:
        h, m = map(int, hora.split(":"))
        agora = datetime.datetime(2026, 12, dia, h, m, tzinfo=levantamento.LUANDA).astimezone(datetime.timezone.utc)
        return levantamento.aberto_agora({"horario": horario or self.SEMANA, **ponto}, agora)

    def test_dentro_e_fora_de_horas(self) -> None:
        for dia, hora, dito in (
            (2, "08:00", "Agora está aberto, até às 12h30"),
            (2, "12:29", "Agora está aberto, até às 12h30"),
            (2, "12:30", "Agora está fechado. Abre hoje às 14h00"),
            (2, "17:59", "Agora está aberto, até às 18h00"),
            (2, "07:59", "Agora está fechado. Abre hoje às 08h00"),
            (2, "18:00", "Agora está fechado. Abre amanhã às 08h00"),
            (5, "13:00", "Agora está fechado. Abre segunda às 08h00"),
            (6, "10:00", "Agora está fechado. Abre amanhã às 08h00"),
            # Em UTC ainda e terca: a hora e a de Luanda.
            (2, "00:30", "Agora está fechado. Abre hoje às 08h00"),
        ):
            with self.subTest(dia=dia, hora=hora):
                self.assertEqual(self._as(dia, hora), dito)

    def test_a_meia_noite_e_a_qualquer_hora(self) -> None:
        self.assertEqual(self._as(2, "23:00", ["00:00-24:00"] * 7), "Agora está aberto")
        self.assertEqual(self._as(2, "23:00", ["00:00-02:00,18:00-24:00"] * 7), "Agora está aberto, até às 02h00")
        self.assertEqual(self._as(2, "23:00", ["18:00-24:00"] * 7), "Agora está aberto, até à meia-noite")

    def test_o_dia_marcado_vale_mais_do_que_o_da_semana(self) -> None:
        fechado = {"diasMarcados": ["2026-12-02/2026-12-03="]}
        self.assertEqual(self._as(2, "10:00", **fechado), "Agora está fechado. Abre sexta às 08h00")
        self.assertEqual(self._as(2, "19:00", diasMarcados=["2026-12-02/2026-12-02=18:30-20:00"]), "Agora está aberto, até às 20h00")
        # «quarta» era a de hoje: uma semana ou mais nao leva o dia.
        self.assertEqual(self._as(2, "10:00", diasMarcados=["2026-12-02/2026-12-08="]), "Agora está fechado")

    def test_a_pergunta_vai_a_loja_sem_modelo(self) -> None:
        for frase in ("tão abertos agora?", "estão abertos agora?", "a loja tá aberta?", "já abriram?", "tá aberto?"):
            self.assertEqual(intencao_por_regras(frase), "info_loja", frase)
        for frase in ("a caixa veio aberta", "quero uma sandália aberta", "tem camisas abertas"):
            self.assertNotEqual(intencao_por_regras(frase), "info_loja", frase)

    def test_sem_horario_nao_se_diz(self) -> None:
        linhas = levantamento.linhas_do_ponto({"nome": "Loja", "endereco": "Rua 1"}, datetime.datetime.now(datetime.timezone.utc), rotulo=None, se_esta_aberto=True)
        self.assertEqual(linhas, ("Morada: Rua 1",))


if __name__ == "__main__":
    unittest.main()
