"""KAM-408: a saida da encomenda, a entrega e a falha, ditas ao cliente.

Os avisos pelo consumidor de eventos real, com a leitura do COM em duplo; e a consulta e o toque no
novo dia pelo grafo. As transicoes e o CAS na base estao em `db/tests_entrada/test_entrega.py`.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from kamba_agr import escolhas, saida
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import guardados
from kamba_agr.tls import saida_da_encomenda as e
from kamba_agr.tls import preparacao as p
from kamba_agr.validador.veredicto import validar
from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada
from test_avisos_guardados import ComGuardados
from test_consulta_da_encomenda import A, Conversa, aberta
from test_eventos import CONTACTO, CONVERSA, TENANT, com_conversa, envelope_cru
from test_preparacao_da_encomenda import ComEventos, do_com, passo
from test_referencia_ao_cliente import ORDEM, envelope_de_paga, leitura

T = e.TEXTOS_DA_ENTREGA_FEITA
PEDIDO = "Pedido: K7Q2M9XA"
#: 26 de Dezembro de 2026 e um sabado.
SABADO = {"dia": "2026-12-26", "periodo": "manha"}
SEGUNDA = {"dia": "2026-12-28", "periodo": "tarde"}
OS_IDS = ("dia:K7Q2M9XA:2026-12-26:manha", "dia:K7Q2M9XA:2026-12-28:tarde")


def do_com_a_entrega(estado: str = "em_transito", version: int = 1, **mais: Any) -> dict[str, Any]:
    """O campo `saida` como o COM o da (`services/com/src/saida/reagendar.ts`)."""
    return {
        "estado": estado, "version": version, "entregaModo": "entrega", "motivo": None, "escolha": None,
        "opcoes": [], **mais,
    }


def lida(estado_da_encomenda: str = "em_entrega", meio: str | None = None, **entrega: Any) -> enc.LeituraDaEncomenda:
    return replace(
        leitura(estado_da_encomenda),
        meio_pagamento=meio,
        pago_minor=2_450_000,
        preparacao=p.ler_preparacao(do_com()),
        saida=e.ler_entrega(do_com_a_entrega(**entrega)),
    )


def falhou(motivo: str = "cliente_ausente", *opcoes: dict[str, str], **mais: Any) -> enc.LeituraDaEncomenda:
    estado = mais.pop("encomenda", "entrega_falhada")
    return lida(estado, **{"estado": "falhada", "version": 2, "motivo": motivo, "opcoes": list(opcoes), **mais})


def mudou(entrega: str = "em_transito", version: int = 1) -> dict[str, Any]:
    return envelope_cru(
        tipo=e.TIPO_DA_ENTREGA,
        payload={"order_id": ORDEM, "entrega": entrega, "entrega_version": version},
    )


class TestOsAvisos(ComEventos):
    def test_a_caminho(self) -> None:
        self.assertEqual(self.entrega(mudou(), lida()), "aplicado")
        [aviso] = self.enviadas
        self.assertEqual(aviso.texto, f"{T['a_caminho']}\n{PEDIDO}")
        self.assertEqual((aviso.contact_id, aviso.conversation_id), (CONTACTO, CONVERSA))
        self.assertTrue(aviso.so_na_janela)
        self.assertEqual((aviso.opcoes, self.passagens.pedidos), ((), []))

    def test_a_caminho_e_por_pagar_diz_quanto_ter_pronto(self) -> None:
        da_cobranca = leitura().cobranca
        em_mao = replace(
            lida("aguarda_pagamento", "numerario_entrega"),
            cobranca=replace(da_cobranca, provider="manual", referencia=None, metodo="cod"),
        )
        self.entrega(mudou(), em_mao)
        self.assertEqual(
            self.enviadas[0].texto,
            f"{T['a_caminho']}\n{PEDIDO}\n{T['paga_ao_receber']}\nValor a pagar: 24 500 Kz",
        )
        self.setUp()
        self.entrega(mudou(), replace(em_mao, cobranca=None))
        self.assertTrue(self.enviadas[0].texto.endswith(T["paga_ao_receber"]))
        self.setUp()
        self.entrega(mudou(), replace(em_mao, estado="em_entrega"))
        self.assertEqual(self.enviadas[0].texto, f"{T['a_caminho']}\n{PEDIDO}", "paga entretanto")

    def test_entregue_e_levantado_deixam_reclamar(self) -> None:
        for modo, frase in (("entrega", "entregue"), ("levantamento", "levantado")):
            with self.subTest(modo=modo):
                self.setUp()
                self.assertEqual(
                    self.entrega(mudou("entregue", 2), lida("entregue", estado="entregue", version=2, entregaModo=modo)),
                    "aplicado",
                )
                [aviso] = self.enviadas
                self.assertEqual(aviso.texto, f"{T[frase]}\n{PEDIDO}")
                self.assertEqual([o.id for o in aviso.opcoes], ["falar_com_humano"])

    def test_a_falha_oferece_os_dias_da_loja_e_a_outra_altura(self) -> None:
        self.assertEqual(self.entrega(mudou("falhada", 2), falhou("cliente_ausente", SABADO, SEGUNDA)), "aplicado")
        [aviso] = self.enviadas
        self.assertEqual(aviso.texto, f"{T['cliente_ausente']}\n{PEDIDO}\n\n{T['que_dia']}")
        self.assertEqual(
            [(o.id, o.rotulo) for o in aviso.opcoes],
            [
                (OS_IDS[0], "Sáb, 26/12, de manhã"),
                (OS_IDS[1], "Seg, 28/12, à tarde"),
                ("falar_com_humano", "Outra altura"),
            ],
        )
        self.assertEqual(self.passagens.pedidos, [])

    def test_nove_dias_e_a_outra_altura_cabem_numa_lista(self) -> None:
        nove = [{"dia": f"2026-12-{d}", "periodo": x} for d in (26, 28, 29) for x in ("manha", "tarde", "noite")]
        self.entrega(mudou("falhada", 2), falhou("outro", *nove))
        botoes, lista = self.enviadas[0].accao()
        self.assertEqual((botoes, len(lista)), ((), 10))
        self.assertTrue(all(len(linha["titulo"]) <= saida.MAXIMO_DO_TITULO for linha in lista))

    def test_sem_dias_a_oferecer_passa_a_um_colega(self) -> None:
        for motivo, frase in (
            ("cliente_ausente", "cliente_ausente"),
            ("morada_nao_encontrada", "morada_nao_encontrada"),
            ("cliente_recusou", "cliente_recusou"),
            ("outro", "falhou"),
            ("um_motivo_novo", "falhou"),
        ):
            with self.subTest(motivo=motivo):
                self.setUp()
                self.assertEqual(self.entrega(mudou("falhada", 2), falhou(motivo)), "aplicado")
                self.assertEqual(self.enviadas, [])
                [pedido] = self.passagens.pedidos
                self.assertEqual(pedido["mensagem"], f"{T[frase]}\n{PEDIDO}\n\n{T['passa_ao_colega']}")
                self.assertEqual(pedido["motivo"], "entrega_falhada")
                self.assertEqual(pedido["resumo"], "A entrega deste pedido falhou. Combine com o cliente como fazer.\nPedido K7Q2M9XA.")

    def test_o_que_a_leitura_ja_nao_confirma_cala_se(self) -> None:
        casos = {
            "ja saiu outra vez": (mudou("falhada", 2), lida(version=3)),
            "o cliente ja escolheu": (mudou("falhada", 2), falhou("outro", escolha=SABADO)),
            "a flag do COM desligou-se": (mudou(), leitura("em_entrega")),
            "o pronto de uma que ja saiu por pagar": (passo(), lida("aguarda_pagamento", "numerario_entrega")),
        }
        for nome, (envelope, resposta) in casos.items():
            with self.subTest(caso=nome):
                self.setUp()
                self.assertEqual(self.entrega(envelope, resposta), "aplicado")
                self.assertEqual((self.enviadas, self.passagens.pedidos), ([], []))

    def test_repetir_o_evento_nao_avisa_outra_vez(self) -> None:
        self.assertEqual(self.entrega(mudou(), lida()), "aplicado")
        self.assertEqual(self.entrega(mudou(), lida()), "duplicado")
        self.assertEqual(len(self.enviadas), 1)

    def test_com_a_janela_fechada_a_falha_nao_passa_a_conversa_as_escuras(self) -> None:
        self.servidor = com_conversa(janela_fechada=True)
        self.assertEqual(self.entrega(mudou("falhada", 2), falhou()), "para_dlq")
        self.assertEqual((self.enviadas, self.passagens.pedidos), ([], []))

    def test_o_pago_de_uma_que_ja_saiu_nao_diz_que_esta_pronta(self) -> None:
        for encomenda, estado in (("em_entrega", "em_transito"), ("entregue", "entregue")):
            with self.subTest(estado=estado):
                self.setUp()
                self.entrega(envelope_de_paga(), lida(encomenda, "numerario_entrega", estado=estado), meios=True)
                self.assertTrue(self.enviadas[0].texto.endswith("O pedido está pago."), self.enviadas[0].texto)


class TestOsGuardados(ComGuardados):
    """A conversa estava com um colega (KAM-475)."""

    flags = {"meios": True}

    def test_a_caminho_e_pago_saem_os_dois_e_o_pronto_nao(self) -> None:
        self.comecar(modo="humano")
        self.aviso(passo(), lida("aguarda_pagamento", "numerario_entrega"))
        self.aviso(mudou("entregue", 2), lida("entregue", "numerario_entrega", estado="entregue", version=2))
        self.aviso(envelope_de_paga())
        self.passa_a("bot")
        ditos = [c["notificacao"].texto for c in self.outbound.chamadas]
        self.assertEqual(len(ditos), 2, ditos)
        self.assertTrue(any(T["entregue"] in t for t in ditos))
        self.assertTrue(any("Recebemos o seu pagamento." in t for t in ditos))

    def test_a_falha_antiga_cala_se_pela_saida_nova(self) -> None:
        self.comecar(modo="humano")
        self.aviso(mudou("falhada", 2), falhou("cliente_ausente", SABADO))
        self.aviso(mudou("em_transito", 3), lida(version=3))
        self.passa_a("bot")
        self.assertEqual([c["notificacao"].texto for c in self.outbound.chamadas], [f"{T['a_caminho']}\n{PEDIDO}"])

    def test_a_resposta_da_loja_a_um_cancelamento_nao_se_perde_com_a_saida(self) -> None:
        self.assertIn("order.exception", guardados._ficam_por_dar(e.TIPO_DA_ENTREGA))

    def test_a_nota_ao_colega_diz_a_falha_sem_prometer_outro_colega(self) -> None:
        self.comecar(modo="humano")
        self.aviso(mudou("falhada", 2), falhou("cliente_ausente"))
        self.ficou_por_dar()
        [nota] = self.nota.textos
        self.assertIn(T["cliente_ausente"], str(nota))
        self.assertNotIn(T["passa_ao_colega"], str(nota))


class TestALeitura(unittest.TestCase):
    def test_o_que_nao_se_percebe_nao_parte_a_leitura(self) -> None:
        for mau in (None, "falhada", {}, {"estado": "outro", "version": 1}, {"estado": "falhada"},
                    {"estado": "falhada", "version": True}):
            with self.subTest(corpo=mau):
                self.assertIsNone(e.ler_entrega(mau))
        com_lixo = do_com_a_entrega("falhada", opcoes=[SABADO, {"dia": "2026-02-30", "periodo": "manha"}, "x",
                                                       {"dia": "2026-12-28", "periodo": "madrugada"}])
        self.assertEqual(e.ler_entrega(com_lixo).opcoes, (e.NovoDia("2026-12-26", "manha"),))

    def test_o_dia_por_extenso(self) -> None:
        for dia, periodo, dito in (
            ("2026-12-26", "manha", "Sábado, 26 de Dezembro, de manhã"),
            ("2026-12-28", "tarde", "Segunda-feira, 28 de Dezembro, à tarde"),
            ("2027-03-01", "noite", "Segunda-feira, 1 de Março, à noite"),
        ):
            self.assertEqual(e.NovoDia(dia, periodo).por_extenso, dito)

    def test_o_toque_so_vale_com_a_nossa_forma(self) -> None:
        self.assertEqual(opcao_seleccionada(OS_IDS[0]), ("dia:", "K7Q2M9XA:2026-12-26:manha"))
        for mau in ("dia:", "dia:K7Q2M9XA", "dia:K7Q2M9XA:2026-13-01:manha", "dia:K7Q2M9XA:20261226:manha",
                    "dia:k7q2m9xa:2026-12-26:manha", OS_IDS[0] + "x", "dia:K7Q2M9XA:2026-12-26:manha:1"):
            with self.subTest(id=mau):
                self.assertIsNone(opcao_seleccionada(mau))
        self.assertIn(saida.PREFIXO_DO_NOVO_DIA, escolhas.SO_POR_TOQUE)

    def test_a_porta_pede_ao_com_o_dia_do_proprio_contacto(self) -> None:
        class Cliente:
            pedidos: list[Any] = []
            resposta: dict[str, Any] = {"numeroPublico": "K7Q2M9XA", "feito": True, "escolha": SABADO}

            def chamar(self, rota: str, ctx: Any, corpo: Any, _tecto: int) -> Any:
                self.pedidos.append((rota, ctx.tenant_id, dict(corpo)))
                return self.resposta

        cliente = Cliente()
        porta = enc.EncomendaPeloCom(cliente)
        pedido = dict(tenant_id=TENANT, contact_id=CONTACTO, order_id=ORDEM, turn_id="wamid.1", **SABADO)
        self.assertEqual(
            porta.escolher_dia(**pedido),
            e.RespostaDoNovoDia("K7Q2M9XA", None, e.NovoDia("2026-12-26", "manha")),
        )
        self.assertEqual(
            cliente.pedidos,
            [(enc.ROTA_DO_NOVO_DIA, TENANT, {"order_id": ORDEM, "contact_id": CONTACTO, **SABADO})],
        )
        for mau in ({}, {"numeroPublico": "K7Q2M9XA", "feito": True}, {"numeroPublico": "K7Q2M9XA", "feito": False}):
            with self.subTest(corpo=mau), self.assertRaises(enc.EncomendaPorLer):
                cliente.resposta = mau
                porta.escolher_dia(**pedido)

    def test_por_escrito_so_um_dia(self) -> None:
        for frase in ("sabado", "sabado de manha", "na segunda a tarde", "amanha", "pode ser segunda feira",
                      "de manha", "dia 26", "26 de dezembro", "26 12", "o segundo", "prefiro a tarde por favor"):
            with self.subTest(frase=frase):
                self.assertTrue(e.escreveu_um_dia(OS_IDS, frase))
        for frase in ("boa tarde", "boa noite", "", "quero cancelar", "quero uma camisa", "nao vou estar sabado",
                      "ja nao quero", "sim"):
            with self.subTest(frase=frase):
                self.assertFalse(e.escreveu_um_dia(OS_IDS, frase))
        self.assertFalse(e.escreveu_um_dia(("falar_com_humano",), "sabado"))
        # Cada palavra casa de uma so maneira: esta frase prendia o processo durante minutos.
        self.assertFalse(e._DIZ_UM_DIA.fullmatch("pode ser " * 200 + "x"))
        self.assertFalse(e.escreveu_um_dia(OS_IDS, "pode ser " * 20 + "sabado"))

    def test_os_textos_fixos_nao_levam_numeros(self) -> None:
        for nome, texto in T.items():
            with self.subTest(texto=nome):
                self.assertTrue(validar(texto, ()).ok)
                self.assertNotRegex(texto, r"\d")


class Porta:
    """A leitura e a escolha do dia. Uma excepcao e o COM em baixo."""

    def __init__(self, resposta: Any = None, do_dia: Any = None) -> None:
        self.resposta, self.do_dia = resposta, do_dia
        self.escolhidos: list[dict[str, str]] = []

    def ler(self, **_: str) -> Any:
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return replace(self.resposta, contact_id="33333333-3333-4333-8333-333333333333")

    def escolher_dia(self, **pedido: str) -> Any:
        self.escolhidos.append(pedido)
        if isinstance(self.do_dia, Exception):
            raise self.do_dia
        return self.do_dia


class TestAConsulta(unittest.TestCase):
    def ve(self, resposta: Any, entrega: str, estado: str = "aguarda_pagamento", **extra: Any) -> Conversa:
        c = Conversa(
            replace(aberta("K7Q2M9XA", estado), preparacao="pronta", entrega=entrega),
            encomenda_a_pagar=Porta(resposta),
            **extra,
        )
        c.diz("como está a minha encomenda?")
        return c

    def test_a_caminho_por_pagar_diz_as_duas_coisas_e_nao_que_esta_pronta(self) -> None:
        c = self.ve(lida("aguarda_pagamento", "numerario_entrega"), "em_transito")
        self.assertIn("O seu pedido está à espera do pagamento.", c.ecra)
        self.assertTrue(c.ecra.endswith("O seu pedido está a caminho."), c.ecra)
        self.assertNotIn("pronto", c.ecra)

    def test_a_caminho_e_paga_di_lo_uma_vez(self) -> None:
        c = self.ve(lida(), "em_transito", "em_entrega")
        self.assertEqual(c.ecra.count("a caminho"), 1, c.ecra)

    def test_entregue_por_confirmar_nao_oferece_pagar(self) -> None:
        c = self.ve(lida("aguarda_pagamento", "numerario_entrega", estado="entregue"), "entregue")
        self.assertIn("O seu pedido foi entregue.", c.ecra)
        self.assertTrue(c.ecra.endswith(T["falta_confirmar"]), c.ecra)
        self.assertNotIn("à espera do pagamento", c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_a_falha_pergunta_o_dia_outra_vez(self) -> None:
        """A janela pode ter estado fechada quando falhou: quem pergunta ouve-o aqui."""
        c = self.ve(falhou("cliente_ausente", SABADO, SEGUNDA), "falhada", "entrega_falhada")
        self.assertTrue(c.ecra.endswith(f"{T['cliente_ausente']}\n{T['que_dia']}"), c.ecra)
        self.assertEqual(c.botoes, (*OS_IDS, "falar_com_humano"))

    def test_a_falha_ja_combinada_diz_o_dia(self) -> None:
        c = self.ve(falhou("cliente_ausente", escolha=SABADO), "falhada", "entrega_falhada")
        self.assertTrue(
            c.ecra.endswith(
                f"{T['por_entregar_outra_vez']}\nNova entrega: Sábado, 26 de Dezembro, de manhã\n{T['para_mudar']}"
            ),
            c.ecra,
        )
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_a_falha_sem_dias_manda_ao_colega(self) -> None:
        c = self.ve(falhou("morada_nao_encontrada"), "falhada", "entrega_falhada")
        self.assertTrue(c.ecra.endswith(f"{T['morada_nao_encontrada']}\n{T['fale_com_o_colega']}"), c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_quem_escreve_o_dia_ve_a_lista_outra_vez_e_nada_se_marca(self) -> None:
        for escrito in ("sábado de manhã", "na segunda", "amanhã", "o segundo", "Sáb, 26/12, de manhã"):
            with self.subTest(escrito=escrito):
                c = self.ve(falhou("cliente_ausente", SABADO, SEGUNDA), "falhada", "entrega_falhada", tradutor=True)
                antes = c.botoes
                self.assertEqual(len(antes), 3)
                c.diz(escrito)
                self.assertEqual(tuple(b["id"] for b in c.botoes), antes)
                self.assertEqual(c.deps.encomenda_a_pagar.escolhidos, [])

    def test_a_lista_diz_a_entrega_e_o_pagamento(self) -> None:
        c = Conversa(
            replace(A, preparacao="pronta", entrega="em_transito"),
            replace(aberta("ZZZZZZZ1", "aguarda_pagamento"), entrega="entregue"),
            replace(aberta("ZZZZZZZ2", "em_entrega"), entrega="em_transito"),
        )
        c.diz("como está a minha encomenda?")
        self.assertEqual(
            [linha.get("descricao") for linha in c.lista[:3]],
            [
                "A caminho, à espera do pagamento · 24 500 Kz",
                "Entregue, à espera do pagamento · 24 500 Kz",
                "A caminho · 24 500 Kz",
            ],
        )

    def test_sem_a_leitura_fica_o_estado(self) -> None:
        c = self.ve(enc.EncomendaPorLer("x"), "entregue")
        self.assertIn("O seu pedido foi entregue.", c.ecra)


class TestOToque(unittest.TestCase):
    def toca(self, do_dia: Any, *encomendas: Any, **mais: Any) -> Conversa:
        self.porta = Porta(lida(), do_dia)
        c = Conversa(*(encomendas or (A,)), encomenda_a_pagar=self.porta)
        c.diz("", "interactive", botao=OS_IDS[0], **mais)
        return c

    def resposta(self, motivo: str | None = None, escolha: Any = None) -> e.RespostaDoNovoDia:
        return e.RespostaDoNovoDia("K7Q2M9XA", motivo, escolha)

    def test_o_dia_fica_combinado(self) -> None:
        c = self.toca(self.resposta(escolha=e.NovoDia(**SABADO)))
        dito = f"{T['combinado']}\nNova entrega: Sábado, 26 de Dezembro, de manhã\n{PEDIDO}\n{T['para_mudar']}"
        self.assertTrue(c.ecra.endswith(dito), c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))
        [pedido] = self.porta.escolhidos
        self.assertEqual((pedido["order_id"], pedido["dia"], pedido["periodo"]), (A.order_id, *SABADO.values()))
        self.assertEqual(pedido["contact_id"], "33333333-3333-4333-8333-333333333333")

    def test_quem_ja_tinha_escolhido_ouve_o_dia_que_vale(self) -> None:
        c = self.toca(self.resposta("ja_reagendada", e.NovoDia(**SEGUNDA)))
        self.assertIn(f"{T['ja_combinado']}\nNova entrega: Segunda-feira, 28 de Dezembro, à tarde", c.ecra)

    def test_uma_recusa_ou_uma_avaria_nunca_diz_que_ficou_combinado(self) -> None:
        for do_dia, dito in (
            (self.resposta("periodo_indisponivel"), f"{PEDIDO}\n{T['dia_indisponivel']}"),
            (self.resposta("ja_nao_se_reagenda"), f"{PEDIDO}\n{T['ja_nao_se_muda']}"),
            (self.resposta("ja_reagendada"), f"{PEDIDO}\n{T['ja_nao_se_muda']}"),
            (enc.EncomendaPorLer("com_NOT_IMPLEMENTED"), p.TEXTOS_DA_PREPARACAO["por_registar"]),
        ):
            with self.subTest(dito=dito):
                c = self.toca(do_dia)
                self.assertTrue(c.ecra.endswith(dito), c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))
                self.assertNotIn(T["combinado"], c.ecra)

    def test_o_sim_a_um_dia_que_ja_nao_ha_leva_a_um_colega(self) -> None:
        self.assertIsNotNone(self.toca(self.resposta("periodo_indisponivel")).diz("sim").get("handoff"))

    def test_o_pedido_de_outra_pessoa_nao_se_marca(self) -> None:
        self.toca(self.resposta(escolha=e.NovoDia(**SABADO)), aberta("ZZZZZZZ1", "entrega_falhada"))
        self.assertEqual(self.porta.escolhidos, [])

    def test_com_o_modelo_em_baixo_o_toque_serve_se_na_mesma(self) -> None:
        self.toca(self.resposta(escolha=e.NovoDia(**SABADO)), degradado={"motivo": "disjuntor"})
        self.assertEqual(len(self.porta.escolhidos), 1)


if __name__ == "__main__":
    unittest.main()
