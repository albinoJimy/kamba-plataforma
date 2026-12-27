"""KAM-411: a mudanca que a loja propoe numa encomenda por pagar, o prazo que prolonga e o pedido que liberta.

Os avisos pelo consumidor real, com a leitura do COM em duplo; a consulta e o toque pelo grafo. As
regras na base estao em `db/tests_entrada/test_gestao_das_vendas.py`.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from kamba_agr import escolhas, saida
from kamba_agr.encomendas_abertas import EncomendasAbertas
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.tls import correccao as k
from kamba_agr.tls.erros import NOT_FOUND, UPSTREAM_DOWN
from kamba_agr.tls.especificacoes import ErroDeBackend
from kamba_agr.validador.veredicto import validar
from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada
from kamba_agr.verticais.vendedor.encomendas import rotulo_da_encomenda
from test_avisos_guardados import ComGuardados, simples
from test_consulta_da_encomenda import A, Conversa
from test_eventos import CONTACTO, TENANT, envelope_cru
from test_preparacao_da_encomenda import ComEventos, passo
from test_preparacao_da_encomenda import lida as preparada
from test_referencia_ao_cliente import ORDEM, leitura, leitura_manual

T = k.TEXTOS_DA_CORRECCAO
CORRECCAO = "5d1f2a9e-0d4b-4e55-9a7c-1b2c3d4e5f61"
OUTRA = "6" + CORRECCAO[1:]
OS_BOTOES = (f"corr:aceitar:{CORRECCAO}", f"corr:recusar:{CORRECCAO}", "falar_com_humano")

DO_COM: dict[str, Any] = {
    "id": CORRECCAO,
    "linhas": [{"nome": "Air Max 90", "qty": 1}, {"nome": "Pilhas  AA 1,5V", "qty": 3}],
    "entregaModo": "entrega",
    "zona": "Talatona",
    "ponto": None,
    "entregaMuda": True,
    "totalMinor": "1250050",
    "currency": "AOA",
}
AS_LINHAS = "1 x Air Max 90\n3 x Pilhas AA 1,5V\nEntrega ao domicílio: Talatona\nNovo total: 12 500,50 Kz"


def com_mudanca(estado: str = "aguarda_pagamento", **mudancas: Any) -> enc.LeituraDaEncomenda:
    return replace(leitura(estado), correccao=k.ler_correccao({**DO_COM, **mudancas}))


def proposta(correccao_id: str = CORRECCAO) -> dict[str, Any]:
    return envelope_cru(
        tipo="order.exception",
        versao=5,
        payload={"order_id": ORDEM, "excepcao": "correccao_proposta", "correccao_id": correccao_id},
    )


def prolongado() -> dict[str, Any]:
    return envelope_cru(tipo="order.exception", versao=5, payload={"order_id": ORDEM, "excepcao": "prazo_prolongado"})


class TestAMudanca(ComEventos):
    def test_mostra_como_fica_e_pergunta(self) -> None:
        self.assertEqual(self.entrega(proposta(), com_mudanca()), "aplicado")
        [aviso] = self.enviadas
        self.assertEqual(aviso.texto, f"{T['proposta']}\n{AS_LINHAS}\nPedido: K7Q2M9XA\n\n{T['pergunta']}")
        self.assertEqual(tuple(o.id for o in aviso.opcoes), OS_BOTOES)
        self.assertEqual(len(aviso.accao()[0]), 3, "cabem os tres em botoes")
        self.assertTrue(aviso.so_na_janela and aviso.efeito)

    def test_o_que_ja_nao_se_pode_aceitar_cala_se(self) -> None:
        for caso, resposta in {
            "retirada": leitura(),
            "trocada por outra": com_mudanca(id=OUTRA),
            "paga": com_mudanca("paga"),
            "em verificacao": com_mudanca("pendente_confirmacao"),
        }.items():
            with self.subTest(caso):
                self.setUp()
                self.assertEqual(self.entrega(proposta(), resposta), "aplicado")
                self.assertEqual(self.enviadas, [])

    def test_a_entrega_so_se_diz_se_muda(self) -> None:
        for mudanca, linha in (
            ({"entregaModo": "levantamento", "ponto": "Loja da Mutamba"}, "Levantar em: Loja da Mutamba"),
            ({"entregaModo": "levantamento"}, "Levantar na loja"),
            ({"entregaMuda": False}, None),
        ):
            with self.subTest(mudanca):
                linhas = k.ler_correccao({**DO_COM, **mudanca}).linhas
                self.assertEqual(linhas[2:-1], () if linha is None else (linha,))

    def test_uma_proposta_que_nao_se_le_inteira_nao_se_mostra(self) -> None:
        """Aceitar com um artigo ou o total por dizer era aceitar outra."""
        for mudanca in (
            {"linhas": []}, {"linhas": [{"nome": "", "qty": 1}]}, {"linhas": [{"nome": "Pilhas", "qty": 0}]},
            {"totalMinor": 1250050}, {"totalMinor": None}, {"currency": "USD"}, {"zona": None}, {"id": None},
        ):
            with self.subTest(mudanca):
                self.assertIsNone(k.ler_correccao({**DO_COM, **mudanca}))
        self.assertIsNone(k.ler_correccao(None))


class TestOPrazo(ComEventos):
    def test_diz_ate_quando_e_mostra_como_pagar(self) -> None:
        resposta = leitura_manual(valida_ate="2026-12-10T11:30:00.000Z")
        self.assertEqual(self.entrega(prolongado(), resposta), "aplicado")
        [aviso] = self.enviadas
        self.assertEqual(aviso.texto, f"{T['prazo']}\nPedido: K7Q2M9XA\nPode pagar até: 10/12/2026 às 12h30")
        self.assertEqual([o.id for o in aviso.opcoes], ["pagar:K7Q2M9XA", "falar_com_humano"])

    def test_paga_cancelada_ou_ja_passado_cala_se(self) -> None:
        for resposta in (
            leitura("paga"), leitura("cancelada"), leitura(com_cobranca=False),
            leitura_manual(valida_ate="2020-01-01T00:00:00.000Z"),
        ):
            self.setUp()
            self.assertEqual(self.entrega(prolongado(), resposta), "aplicado")
            self.assertEqual(self.enviadas, [])


class TestALojaCancelou(ComEventos):
    def test_nao_diz_que_a_loja_nao_confirmou(self) -> None:
        self.assertEqual(self.entrega(simples("order.cancelled", motivo="loja_liberta"), leitura("cancelada")), "aplicado")
        self.assertEqual([a.texto for a in self.enviadas], [handlers.TEXTO_DA_LOJA_QUE_CANCELOU])

    def test_a_de_antes_de_uma_mudanca_aceite_nao_se_diz(self) -> None:
        """Quem aceitou ja ouviu falar do pedido novo: «cancelada» assustava-o."""
        cru = simples("order.cancelled", motivo="correccao_aceite")
        self.assertEqual(self.entrega(cru, leitura("cancelada")), "aplicado")
        self.assertEqual(self.enviadas, [])


class TestGuardados(ComGuardados):
    """Com um colega na conversa, guarda-se, e na volta diz-se o que ainda for verdade."""

    def volta(self, resposta: Any) -> list[str]:
        self.encomendas.resposta = resposta
        self.passa_a("bot")
        return [c["notificacao"].texto for c in self.outbound.chamadas]

    def test_a_mudanca_e_o_pronto_saem_os_dois(self) -> None:
        self.comecar(modo="humano")
        resposta = replace(preparada("aguarda_pagamento", "numerario_loja"), correccao=com_mudanca().correccao)
        self.aviso(passo(), resposta)
        self.aviso(proposta(), resposta)
        ditos = self.volta(resposta)
        self.assertEqual(len(ditos), 2, ditos)
        self.assertTrue(ditos[0].startswith(T["proposta"]), "a pergunta primeiro")

    def test_dois_prolongamentos_dao_um_aviso(self) -> None:
        self.comecar(modo="humano")
        resposta = leitura_manual(valida_ate="2026-12-10T11:30:00.000Z")
        self.aviso(prolongado(), resposta)
        self.aviso(prolongado(), resposta)
        self.assertEqual(len(self.volta(resposta)), 1)

    def test_uma_mudanca_trocada_por_outra_so_pergunta_pela_ultima(self) -> None:
        self.comecar(modo="humano")
        self.aviso(proposta(), com_mudanca())
        self.aviso(proposta(OUTRA), com_mudanca(id=OUTRA))
        self.assertEqual(len(self.volta(com_mudanca(id=OUTRA))), 1)
        self.assertEqual(self.outbound.chamadas[0]["notificacao"].opcoes[0].id, f"corr:aceitar:{OUTRA}")

    def test_retirada_entretanto_nao_se_pergunta(self) -> None:
        self.comecar(modo="humano")
        self.aviso(proposta(), com_mudanca())
        self.assertEqual(self.volta(leitura()), [])


class Respostas:
    """A porta da leitura e da resposta. Uma excepcao e o COM em baixo; `None`, a de outra pessoa."""

    def __init__(self, resposta: Any = None, lida: Any = None) -> None:
        self.resposta, self.lida = resposta, lida
        self.dadas: list[dict[str, Any]] = []

    def ler(self, **_: str) -> Any:
        return replace(self.lida, contact_id="33333333-3333-4333-8333-333333333333")

    def responder_correccao(self, **pedido: Any) -> Any:
        self.dadas.append(pedido)
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


class TestNaConversa(unittest.TestCase):
    def ve(self, lida: Any, **extra: Any) -> Conversa:
        self.porta = Respostas(lida=lida)
        c = Conversa(replace(A, correccao=True), encomenda_a_pagar=self.porta, **extra)
        c.diz("como está a minha encomenda?")
        return c

    def test_a_consulta_volta_a_perguntar(self) -> None:
        """Com a janela fechada a pergunta nao saiu: quem consulta o pedido encontra-a aqui."""
        c = self.ve(com_mudanca())
        self.assertTrue(c.ecra.endswith(f"{T['proposta']}\n{AS_LINHAS}\n{T['pergunta']}"), c.ecra)
        self.assertEqual(c.botoes, OS_BOTOES)

    def test_retirada_entre_as_duas_leituras_mostra_se_como_pagar(self) -> None:
        self.assertEqual(self.ve(leitura()).botoes, ("pagar:K7Q2M9XA", "falar_com_humano"))

    def test_responder_por_escrito_mostra_os_botoes_outra_vez(self) -> None:
        for escrito in ("sim", "aceito", "Não aceito a mudança", "pode ser", "prefiro manter como está", "o primeiro",
                        "não quero", "Não quero a mudança", "deixa estar", "Aceitar mudança", "Manter como está", "tá bom",
                        "aceito sim", "concordo com a mudança", "não, deixa como está"):
            with self.subTest(escrito):
                c = self.ve(com_mudanca(), tradutor=True)
                c.diz(escrito)
                self.assertEqual(tuple(b["id"] for b in c.botoes), OS_BOTOES)
                self.assertEqual(self.porta.dadas, [], "so o toque aceita")
                self.assertNotIn("cancelar", c.ecra)

    def test_quem_diz_que_pagou_nao_ouve_a_pergunta(self) -> None:
        """Aceitar cancelava a encomenda que ele acabou de pagar."""
        c = self.ve(com_mudanca())
        c.diz("já paguei")
        self.assertNotIn(T["pergunta"], c.ecra)
        self.assertNotIn(OS_BOTOES[0], c.botoes)

    def test_na_lista_ve_se_qual_espera_resposta(self) -> None:
        self.assertEqual(rotulo_da_encomenda(replace(A, correccao=True)), "Mudança por responder")
        self.assertNotEqual(rotulo_da_encomenda(A), "Mudança por responder")

    def test_outro_assunto_nao_e_uma_resposta(self) -> None:
        for frase in ("quero pilhas", "nao quero pilhas", "aceitam multicaixa", "sim mas quanto custa", ""):
            with self.subTest(frase):
                self.assertFalse(k.respondeu_a_correccao(OS_BOTOES, frase))
        self.assertFalse(k.respondeu_a_correccao(("falar_com_humano",), "sim"))

    def toca(self, resposta: Any, qual: str = "aceitar") -> Conversa:
        self.porta = Respostas(resposta)
        c = Conversa(A, encomenda_a_pagar=self.porta)
        c.toca(f"corr:{qual}:{CORRECCAO}")
        return c

    def test_aceitar_diz_o_numero_novo(self) -> None:
        c = self.toca(k.RespostaDaCorreccao("NNNN0001", None, True))
        self.assertTrue(c.ecra.endswith(f"{T['aceite']}\nPedido: NNNN0001"), c.ecra)
        [dada] = self.porta.dadas
        self.assertEqual((dada["correccao_id"], dada["aceite"]), (CORRECCAO, True))
        self.assertEqual(dada["contact_id"], "33333333-3333-4333-8333-333333333333")

    def test_recusar_deixa_o_pedido_como_estava(self) -> None:
        c = self.toca(k.RespostaDaCorreccao("K7Q2M9XA", None, False), "recusar")
        self.assertTrue(c.ecra.endswith(f"{T['recusada']}\nPedido: K7Q2M9XA"), c.ecra)
        self.assertIs(self.porta.dadas[0]["aceite"], False)
        self.assertEqual(c.botoes, ("pagar:K7Q2M9XA", "falar_com_humano"), "continua por pagar")

    def test_uma_recusa_ou_uma_avaria_nunca_diz_que_esta_feito(self) -> None:
        for resposta, dito in (
            (k.RespostaDaCorreccao("K7Q2M9XA", "sem_stock"), f"Pedido: K7Q2M9XA\n{T['sem_stock']}"),
            (k.RespostaDaCorreccao("K7Q2M9XA", "ja_nao_vale"), f"{T['ja_nao_vale']}\nPedido: K7Q2M9XA"),
            (None, T["ja_nao_vale"]),
            (enc.EncomendaPorLer("x"), T["por_registar"]),
        ):
            with self.subTest(resposta):
                c = self.toca(resposta)
                self.assertTrue(c.ecra.endswith(dito), c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_com_o_modelo_em_baixo_o_toque_serve_se_na_mesma(self) -> None:
        self.porta = Respostas(k.RespostaDaCorreccao("NNNN0001", None, True))
        c = Conversa(A, encomenda_a_pagar=self.porta)
        c.diz("", "interactive", botao=OS_BOTOES[0], degradado={"motivo": "disjuntor"})
        self.assertEqual(len(self.porta.dadas), 1)


class TestAForma(unittest.TestCase):
    def test_o_toque_so_vale_com_a_nossa_forma(self) -> None:
        self.assertEqual(opcao_seleccionada(OS_BOTOES[0]), ("corr:", f"aceitar:{CORRECCAO}"))
        for mau in ("corr:", f"corr:{CORRECCAO}", f"corr:sim:{CORRECCAO}", OS_BOTOES[0] + "0", "corr:aceitar:x"):
            with self.subTest(mau):
                self.assertIsNone(opcao_seleccionada(mau))
        self.assertIn(saida.PREFIXO_DA_CORRECCAO, escolhas.SO_POR_TOQUE)
        self.assertTrue(all(len(t) <= saida.MAXIMO_DO_TITULO for t in saida.RESPOSTAS_DA_CORRECCAO.values()))

    def test_a_porta_responde_pelo_proprio_contacto(self) -> None:
        class Cliente:
            def __init__(self, resposta: Any) -> None:
                self.resposta, self.pedidos = resposta, []

            def chamar(self, rota: str, ctx: Any, corpo: Any, _tecto: int) -> Any:
                self.pedidos.append((rota, ctx.tenant_id, dict(corpo)))
                if isinstance(self.resposta, Exception):
                    raise self.resposta
                return self.resposta

        def pede(resposta: Any) -> Any:
            self.cliente = Cliente(resposta)
            return enc.EncomendaPeloCom(self.cliente).responder_correccao(
                tenant_id=TENANT, contact_id=CONTACTO, correccao_id=CORRECCAO, aceite=True, turn_id="wamid.1"
            )

        feita = pede({"feito": True, "aceite": True, "numeroPublico": "NNNN0001"})
        self.assertEqual(feita, k.RespostaDaCorreccao("NNNN0001", None, True))
        corpo = {"correccao_id": CORRECCAO, "contact_id": CONTACTO, "aceite": True}
        self.assertEqual(self.cliente.pedidos, [(enc.ROTA_DA_CORRECCAO, TENANT, corpo)])
        self.assertEqual(pede({"feito": False, "motivo": "sem_stock", "numeroPublico": "K7Q2M9XA"}).motivo, "sem_stock")
        self.assertIsNone(pede(ErroDeBackend(NOT_FOUND)))
        with self.assertRaises(ErroDeBackend):
            pede(ErroDeBackend(UPSTREAM_DOWN))
        for sem_desfecho in ({}, {"feito": True, "numeroPublico": "NNNN0001"}, {"feito": True, "aceite": True}):
            with self.assertRaises(enc.EncomendaPorLer):
                pede(sem_desfecho)

    def test_a_lista_diz_que_ha_uma_mudanca_a_espera(self) -> None:
        linha = {"orderId": ORDEM, "numeroPublico": "K7Q2M9XA", "estado": "aguarda_pagamento", "contactId": CONTACTO}

        class Cliente:
            def chamar(self, *_: Any) -> Any:
                return {"itens": [{**linha, "correccaoProposta": True}, linha]}

        lidas = EncomendasAbertas(Cliente()).ler(tenant_id=TENANT, contact_id=CONTACTO, turn_id="t")
        self.assertEqual([e.correccao for e in lidas], [True, False])

    def test_os_textos_fixos_nao_levam_numeros(self) -> None:
        for nome, texto in {**T, "liberta": handlers.TEXTO_DA_LOJA_QUE_CANCELOU}.items():
            with self.subTest(nome):
                self.assertTrue(validar(texto, ()).ok)
                self.assertNotRegex(texto, r"\d")


if __name__ == "__main__":
    unittest.main()
