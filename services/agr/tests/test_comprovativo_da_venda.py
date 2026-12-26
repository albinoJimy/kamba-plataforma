"""KAM-407: o comprovativo da venda, com a flag `KAMBA_COMPROVATIVO_DA_VENDA`.

Os sete ramos do ticket, o reenvio pela consulta (KAM-409), e o que nunca pode acontecer: perder a
confirmacao do pagamento por causa dele, ou mostrar o de outra pessoa. O SQL da leitura corre contra
a base em `db/tests_encomendas/test_referencia_ao_cliente.py`, e a forma da resposta mede-se em
`services/com/tests/payments.referencia_ao_cliente.test.ts`.

**O oraculo escreve-se aqui**: os textos esperados nao se importam do alvo.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import re
import unittest
from pathlib import Path

from base_de_eventos import OutboundEspiao
from kamba_agr import saida
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.eventos.notificacao import NotificacaoIndisponivel
from kamba_agr.tls import comprovativo
from kamba_agr.tls.erros import NOT_FOUND, UPSTREAM_DOWN, ToolResult, falha
from kamba_agr.verticais.vendedor import textos
from kamba_agr.verticais.vendedor.leitura import pede_o_comprovativo
from test_avisos_guardados import AVISOS, ComGuardados
from test_consulta_da_encomenda import CONTACTO as DO_CLIENTE
from test_consulta_da_encomenda import TENANT as DA_LOJA
from test_consulta_da_encomenda import Conversa, aberta
from test_referencia_ao_cliente import (
    CONTACTO,
    LIDO_EM,
    NUMERO_PUBLICO,
    ORDEM,
    TENANT,
    EncomendaFixa,
    com_conversa,
    corpo,
    envelope_de_paga,
    monta,
)

ESPERADO = (
    "Comprovativo do pedido K7Q2M9XA\n"
    "- 2 × Camisa azul: 10 000 Kz\n"
    "- 1 × Air Max 90: 35 000,50 Kz\n"
    "- Entrega (Talatona): 1 500 Kz\n"
    "Total: 46 500,50 Kz\n"
    "Valor recebido: 46 500,50 Kz\n"
    "Meio de pagamento: Transferência\n"
    "Confirmado em: 25/12/2026 às 14h30\n"
    "Este comprovativo não é factura nem recibo fiscal. Se precisar de factura, escreva «falar com um colega»."
)
CONFIRMACAO = "Recebemos o seu pagamento. O pedido está pago, e vamos prepará-lo."
DE_SEMPRE = "O seu pagamento foi confirmado. Vamos preparar o seu pedido."

RESPOSTA = {
    "orderId": ORDEM,
    "numeroPublico": NUMERO_PUBLICO,
    "estado": "paga",
    "contactId": CONTACTO,
    "cobranca": None,
    "meioPagamento": "transferencia",
    "pago": {"valorMinor": "4650050", "currency": "AOA"},
    "pagamento": None,
    "lidoEm": LIDO_EM,
    "comprovativo": {
        "linhas": [
            {"nome": "Camisa azul", "qty": 2, "totalMinor": "1000000"},
            {"nome": "Air Max 90", "qty": 1, "totalMinor": "3500050"},
        ],
        "entrega": {"zona": "Talatona", "taxaMinor": "150000"},
        "totalMinor": "4650050",
        "currency": "AOA",
        "metodo": "manual",
        "pagaAt": "2026-12-25T13:30:00.000Z",
    },
}


def resposta(**do_comprovativo) -> dict:
    """A resposta do COM, com campos do comprovativo mudados."""
    lida = copy.deepcopy(RESPOSTA)
    lida["comprovativo"].update(do_comprovativo)
    return lida


def lida(corpo_do_com: dict | None = None, *, ligada: bool = True, avisos: list | None = None):
    return enc.ler_resposta(
        corpo_do_com or resposta(),
        ORDEM,
        comprovativo=ligada,
        aviso=None if avisos is None else avisos.append,
    )


class TestOTexto(unittest.TestCase):
    def test_leva_a_referencia_as_linhas_o_total_o_metodo_e_a_data_de_luanda(self) -> None:
        self.assertEqual(lida().comprovativo, ESPERADO)

    def test_com_a_flag_desligada_ou_um_com_anterior_nao_ha_comprovativo(self) -> None:
        self.assertIsNone(lida(ligada=False).comprovativo)
        anterior = resposta()
        del anterior["comprovativo"]
        avisos: list[str] = []
        self.assertIsNone(lida(anterior, avisos=avisos).comprovativo)
        self.assertEqual(avisos, [])

    def test_so_se_diz_o_meio_escolhido_se_foi_por_ele_que_se_pagou(self) -> None:
        for meio, metodo, dito in (
            ("multicaixa_express", "referencia", "Multicaixa Express"),
            ("numerario_entrega", "cod", "Numerário na entrega"),
            ("numerario_loja", "manual", "Transferência"),
            (None, "referencia", "Pagamento por referência"),
            (None, "cod", "Numerário"),
            (None, "express_push", "Multicaixa Express"),
        ):
            with self.subTest(meio=meio, metodo=metodo):
                texto = lida(dict(resposta(metodo=metodo), meioPagamento=meio)).comprovativo
                self.assertIn(f"\nMeio de pagamento: {dito}\n", texto)

    def test_um_valor_recebido_diferente_do_total_diz_se(self) -> None:
        outro = dict(resposta(), pago={"valorMinor": "4700000", "currency": "AOA"})
        self.assertIn("Total: 46 500,50 Kz\nValor recebido: 47 000 Kz\n", lida(outro).comprovativo)

    def test_validacao_um_artigo_sem_nome_leva_o_de_recurso_e_diz_se_no_registo(self) -> None:
        avisos: list[str] = []
        linhas = [{"nome": " \n ", "qty": 1, "totalMinor": "4500050"}]
        texto = lida(resposta(linhas=linhas), avisos=avisos).comprovativo
        self.assertIn("- 1 × Artigo: 45 000,50 Kz\n", texto)
        self.assertEqual(avisos, ["nome_de_recurso"])

    def test_um_nome_da_loja_nao_acrescenta_linhas_nem_enche_a_mensagem(self) -> None:
        # O U+202E inverte a ordem do que vem a seguir no ecra.
        nome = "Camisa\n\u202eTotal: 1 Kz " + "x" * 300
        linhas = [{"nome": nome, "qty": 1, "totalMinor": "4500050"}]
        texto = lida(resposta(linhas=linhas)).comprovativo
        self.assertEqual(len(texto.split("\n")), len(ESPERADO.split("\n")) - 1)
        self.assertIn("- 1 × Camisa Total: 1 Kz xxx", texto)
        self.assertLess(max(map(len, texto.split("\n"))), 110)

    def test_uma_encomenda_enorme_cabe_na_mensagem_e_o_total_continua_certo(self) -> None:
        linhas = [{"nome": "x" * 200, "qty": 1, "totalMinor": "100000"} for _ in range(200)]
        texto = lida(resposta(linhas=linhas, entrega=None, totalMinor="20000000")).comprovativo
        self.assertLess(len(texto), 4096)
        self.assertIn("- E mais 180 artigos: 180 000 Kz\nTotal: 200 000 Kz\n", texto)

    def test_o_que_nao_se_escreve_certo_nao_se_escreve_e_diz_se_porque(self) -> None:
        for motivo, mudancas in (
            ("sem_linhas", {"linhas": []}),
            ("quantidade_ilegivel", {"linhas": [{"nome": "A", "qty": 0, "totalMinor": "1"}]}),
            ("valor_ilegivel", {"linhas": [{"nome": "A", "qty": 1, "totalMinor": 1.5}]}),
            ("total_nao_bate", {"totalMinor": "4650051"}),
            ("outra_moeda", {"currency": "USD"}),
            ("entrega_ilegivel", {"entrega": "Talatona"}),
            ("metodo_desconhecido", {"metodo": "outro"}),
            ("data_ilegivel", {"pagaAt": "ontem"}),
            ("data_ilegivel", {"pagaAt": None}),
        ):
            with self.subTest(motivo=motivo, **mudancas):
                avisos: list[str] = []
                leitura = lida(resposta(**mudancas), avisos=avisos)
                self.assertIsNone(leitura.comprovativo)
                self.assertEqual(avisos, [motivo])
                # A confirmacao do pagamento sai na mesma, como antes.
                self.assertIn("Valor recebido: 46 500,50 Kz", handlers.texto_do_pagamento(leitura))

    def test_os_estados_e_os_metodos_sao_os_do_com_e_da_base(self) -> None:
        raiz = Path(__file__).resolve().parents[3]
        ts = (raiz / "services/com/src/payments/referencia_ao_cliente.ts").read_text("utf-8")
        lista = re.search(r"ESTADOS_COM_COMPROVATIVO[^=]*= \[(.*?)\]", ts, re.S)[1]
        self.assertEqual(tuple(re.findall(r'"(\w+)"', lista)), comprovativo.ESTADOS_COM_COMPROVATIVO)
        ledger = (raiz / "db/migrations/versions/0029_ledger_de_pagamentos.py").read_text("utf-8")
        metodos = re.search(r"^METODOS = \((.*)\)$", ledger, re.M)[1]
        self.assertEqual(set(re.findall(r"'(\w+)'", metodos)), set(comprovativo.TITULO_DO_METODO))


class TestAoPassarAPaga(unittest.TestCase):
    """O aviso do `order.paid`, pelo consumidor inteiro."""

    def setUp(self) -> None:
        self.servidor = com_conversa()
        self.outbound = OutboundEspiao()

    def entregar(self, encomendas, **opcoes) -> str:
        consumidor = monta(
            self.servidor, encomendas=encomendas, outbound=self.outbound, comprovativo=True, **opcoes
        )
        return asyncio.run(consumidor.entregar(corpo(envelope_de_paga()))).desfecho

    @property
    def ditas(self) -> list[str]:
        return [c["notificacao"].texto for c in self.outbound.chamadas]

    def test_feliz_a_encomenda_paga_manda_o_comprovativo_com_a_confirmacao(self) -> None:
        self.assertEqual(self.entregar(EncomendaFixa(lida())), "aplicado")
        self.assertEqual(self.ditas, [f"{CONFIRMACAO}\n\n{ESPERADO}"])

    def test_com_a_flag_desligada_fica_a_mensagem_de_sempre(self) -> None:
        encomendas = EncomendaFixa(lida())
        consumidor = monta(self.servidor, encomendas=encomendas, outbound=self.outbound)
        asyncio.run(consumidor.entregar(corpo(envelope_de_paga())))
        self.assertEqual((self.ditas, encomendas.pedidos), ([DE_SEMPRE], []))

    def test_a_preparacao_e_o_numerario_mudam_a_confirmacao_e_nao_o_comprovativo(self) -> None:
        em_numerario = dict(resposta(metodo="cod"), meioPagamento="numerario_loja")
        self.entregar(EncomendaFixa(lida(em_numerario)))
        self.assertTrue(
            self.ditas[0].startswith("Recebemos o seu pagamento. O pedido está pago.\n\nComprovativo do pedido")
        )

    def test_sem_comprovativo_certo_a_confirmacao_nao_se_perde(self) -> None:
        self.assertEqual(self.entregar(EncomendaFixa(lida(resposta(totalMinor="1")))), "aplicado")
        self.assertEqual(
            self.ditas,
            [
                "Recebemos o seu pagamento.\nPedido: K7Q2M9XA\nValor recebido: 46 500,50 Kz\n"
                "O pedido está pago, e vamos prepará-lo."
            ],
        )

    def test_timeout_sem_resposta_do_com_repete_pela_escada_e_depois_sai_um_so(self) -> None:
        with self.assertRaises(EntregaPorRepetir) as erro:
            self.entregar(EncomendaFixa(erro=enc.EncomendaSemResposta("com_indisponivel")))
        self.assertGreater(erro.exception.atraso_ms, 0)
        self.assertEqual(self.ditas, [])
        self.assertEqual(self.entregar(EncomendaFixa(lida())), "aplicado")
        self.assertEqual(len(self.ditas), 1)

    def test_concorrente_o_mesmo_evento_manda_um_so(self) -> None:
        encomendas = EncomendaFixa(lida())
        self.assertEqual(self.entregar(encomendas), "aplicado")
        self.assertEqual(self.entregar(encomendas), "duplicado")
        self.assertEqual(len(self.ditas), 1)
        self.assertEqual(len({c["chave"] for c in self.outbound.chamadas}), 1)

    def test_transitoria_o_envio_recusado_repete_e_a_mensagem_sai_uma_vez(self) -> None:
        envio = self.outbound.notificar

        def recusa(**_pedido):
            raise NotificacaoIndisponivel("limite de taxa")

        self.outbound.notificar = recusa
        with self.assertRaises(EntregaPorRepetir):
            self.entregar(EncomendaFixa(lida()))
        self.outbound.notificar = envio
        self.assertEqual(self.entregar(EncomendaFixa(lida())), "aplicado")
        self.assertEqual(self.ditas, [f"{CONFIRMACAO}\n\n{ESPERADO}"])

    def test_parcial_enviado_e_a_marca_a_falhar_repete_com_a_mesma_chave(self) -> None:
        """A chave igual e o que faz a `agent_replies` nao inserir segunda mensagem."""
        envio = self.outbound.notificar

        def cai_depois_de_enviar(**pedido):
            envio(**pedido)
            raise NotificacaoIndisponivel("caiu depois de enviar")

        self.outbound.notificar = cai_depois_de_enviar
        with self.assertRaises(EntregaPorRepetir):
            self.entregar(EncomendaFixa(lida()))
        self.outbound.notificar = envio
        self.assertEqual(self.entregar(EncomendaFixa(lida())), "aplicado")
        self.assertEqual(len({c["chave"] for c in self.outbound.chamadas}), 1)

    def test_permanente_fora_da_janela_fica_registado_que_nao_saiu_e_continua_na_consulta(self) -> None:
        self.outbound = OutboundEspiao("sem_template")
        self.assertEqual(self.entregar(EncomendaFixa(lida())), "para_dlq")
        self.assertEqual(self.servidor.dlq[0]["erro"], "sem_template")
        # Com o *template* aprovado sai so a confirmacao dele, que nao leva valores nenhuns.
        notificacao = self.outbound.chamadas[0]["notificacao"]
        self.assertEqual((notificacao.template, notificacao.parametros), ("order_paid", ()))
        c = conversa(PAGO)
        c.toca(VER)
        self.assertIn(ESPERADO, c.ecra)


class TestGuardadoEnquantoUmColegaFala(ComGuardados):
    """KAM-475: o aviso guardado sai na volta, e o que veio depois nao leva o comprovativo com ele."""

    flags = {"comprovativo": True}

    def setUp(self) -> None:
        self.comecar(modo="humano")

    def test_o_pronto_nao_cala_o_comprovativo(self) -> None:
        self.aviso(envelope_de_paga(), lida())
        self.aviso(AVISOS["pronto"][0], dataclasses.replace(AVISOS["pronto"][1], comprovativo=ESPERADO))
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)
        # O comprovativo primeiro: depois do «pronto» lia-se fora de ordem.
        self.assertEqual([t.endswith(ESPERADO) for t in self.textos], [True, False])
        self.assertEqual(self.linhas, [("enviado", "conversa_voltou")] * 2)

    def test_entregue_entretanto_sai_na_mesma_e_nao_diz_que_vai_preparar(self) -> None:
        self.aviso(envelope_de_paga(), lida())
        self.encomendas.resposta = lida(dict(resposta(), estado="entregue"))
        self.passa_a("bot")
        self.assertEqual(self.textos, [f"Recebemos o seu pagamento. O pedido está pago.\n\n{ESPERADO}"])

    def test_em_disputa_entretanto_o_comprovativo_sai_na_mesma(self) -> None:
        """O COM ainda o da em disputa, e a `AINDA_E_VERDADE` nao traz esse estado."""
        self.aviso(envelope_de_paga(), lida())
        self.encomendas.resposta = lida(dict(resposta(), estado="em_disputa"))
        self.passa_a("bot")
        self.assertTrue(self.textos and self.textos[0].endswith(ESPERADO), self.textos)

    def test_reembolsado_entretanto_cala_se(self) -> None:
        self.aviso(envelope_de_paga(), lida())
        self.encomendas.resposta = lida(dict(resposta(), estado="reembolsada", comprovativo=None))
        self.passa_a("bot")
        self.assertEqual((self.textos, self.linhas), ([], [("calado", "ja_nao_e_verdade")]))


class ToolsDosPedidos:
    """O `get_order_status` do contacto: devolve o id, como o COM."""

    def __init__(self, **estados: str) -> None:
        self.estados = estados

    async def invoke(self, _ctx, nome, argumentos, **_):
        estado = self.estados.get(argumentos.get("order_id"))
        if nome != "get_order_status" or estado is None:
            return falha(NOT_FOUND)
        if estado == "em_baixo":
            return falha(UPSTREAM_DOWN)
        numero = argumentos["order_id"]
        return ToolResult(ok=True, data={"order_id": f"id-{numero}", "numero_publico": numero, "estado": estado})


PAGO = aberta("K7Q2M9XA", "paga")
VER = f"comprovativo:{PAGO.numero_publico}"
COLEGA = "falar_com_humano"
INDISPONIVEL = (
    "Não consegui obter agora o comprovativo deste pedido. Tente outra vez daqui a pouco. Pode "
    "também falar com um colega da loja."
)


def do_cliente(corpo_do_com: dict | None = None, *, contacto: str = DO_CLIENTE):
    return lida(dict(corpo_do_com or resposta(), contactId=contacto))


def conversa(*abertas, cobranca=None, estados=None, **extra) -> Conversa:
    tools = ToolsDosPedidos(**(estados if estados is not None else {e.numero_publico: e.estado for e in abertas}))
    portas = {"comprovativo": True, "tradutor": True, "jornada": True, **extra}
    return Conversa(*abertas, tools=tools, cobranca=cobranca or do_cliente(), **portas)


#: Vai a frente da primeira resposta de cada conversa.
APRESENTACAO = "Sou o assistente automatico de Casa Bela.\n"


class TestReenvioPelaConsulta(unittest.TestCase):
    def ecra(self, c: Conversa) -> str:
        return c.ecra.removeprefix(APRESENTACAO)

    def ids(self, c: Conversa) -> list[str]:
        return [b if isinstance(b, str) else b["id"] for b in c.saida.enviadas[-1][2]]

    def test_um_pedido_pago_oferece_o_comprovativo_e_o_toque_mostra_o(self) -> None:
        c = conversa(PAGO)
        c.diz("como está o meu pedido?")
        self.assertEqual(self.ids(c), [VER, COLEGA])
        c.toca(VER)
        self.assertEqual((self.ecra(c), self.ids(c)), (ESPERADO, []))
        self.assertEqual(c.cobrancas.pedidos[-1]["order_id"], "id-K7Q2M9XA")
        self.assertEqual(c.cobrancas.pedidos[-1]["tenant_id"], DA_LOJA)

    def test_pede_se_as_vezes_que_se_quiser(self) -> None:
        c = conversa(PAGO)
        c.toca(VER)
        c.toca(VER)
        self.assertEqual([t.removeprefix(APRESENTACAO) for t in c.saida.textos], [ESPERADO, ESPERADO])

    def test_por_escrito_o_cliente_chega_ao_botao(self) -> None:
        for frase in ("quero o comprovativo", "manda-me o recibo", "preciso de um recibo"):
            with self.subTest(frase=frase):
                c = conversa(PAGO)
                c.diz(frase)
                self.assertEqual(self.ids(c), [VER, COLEGA])

    def test_quem_precisa_de_factura_faz_o_que_o_comprovativo_diz_e_chega_a_um_colega(self) -> None:
        c = conversa(PAGO)
        c.toca(VER)
        frase = re.search(r"escreva «(.+)»", c.ecra)[1]
        self.assertEqual(c.diz(frase)["intent"], "humano")

    def test_o_que_mais_se_pediu_na_mesma_mensagem_vem_primeiro(self) -> None:
        for frase in (
            "quero falar com um colega, preciso do recibo", "preciso de um recibo com NIF, quero falar com um colega",
            "quero comprar 2 camisas e manda o recibo", "a que horas fecham? preciso do recibo",
        ):
            with self.subTest(frase=frase):
                com, sem = conversa(PAGO).diz(frase), conversa(PAGO, comprovativo=False).diz(frase)
                self.assertEqual(com["intent"], sem["intent"])
                self.assertNotEqual(com["intent"], "encomenda")

    def test_sem_nada_por_concluir_mostra_o_ultimo_que_se_pagou(self) -> None:
        c = conversa()
        fechadas = (aberta("K7Q2M9XB", "cancelada"), aberta(PAGO.numero_publico, "entregue"), aberta("K7Q2M9XC", "entregue"))
        ler = c.encomendas.ler
        c.encomendas.ler = lambda **p: fechadas if p.get("com_concluidas") else ler(**p)
        c.diz("quero o comprovativo")
        self.assertEqual(self.ids(c), [VER, COLEGA])
        # Quem nao pede o comprovativo ouve o de sempre.
        c.diz("como está o meu pedido?")
        self.assertIn("nenhum pedido por concluir", c.ecra)

    def test_um_pedido_entregue_chega_se_a_ele_pelo_numero(self) -> None:
        c = conversa(estados={PAGO.numero_publico: "entregue"})
        c.diz(f"como está o pedido {PAGO.numero_publico}?")
        self.assertEqual(self.ids(c), [VER, COLEGA])
        c.toca(VER)
        self.assertEqual(self.ecra(c), ESPERADO)

    def test_com_a_flag_desligada_nao_se_oferece_e_um_botao_antigo_responde(self) -> None:
        sem = conversa(PAGO, comprovativo=False)
        sem.diz("como está o meu pedido?")
        self.assertEqual(self.ids(sem), [COLEGA])
        antigo = conversa(PAGO, comprovativo=False, cobranca=lida(dict(resposta(), contactId=DO_CLIENTE), ligada=False))
        antigo.toca(VER)
        self.assertEqual((self.ecra(antigo), self.ids(antigo)), (INDISPONIVEL, [COLEGA]))

    def test_so_um_pedido_pago_o_oferece(self) -> None:
        for estado in textos.ROTULO_DO_ESTADO:
            with self.subTest(estado=estado):
                c = conversa(aberta(PAGO.numero_publico, estado))
                c.diz("como está o meu pedido?")
                self.assertEqual(VER in self.ids(c), estado in comprovativo.ESTADOS_COM_COMPROVATIVO)

    def test_o_pedido_de_outra_pessoa_responde_como_um_que_nao_existe(self) -> None:
        nao_existe = conversa(estados={})
        nao_existe.toca(VER)
        self.assertEqual(nao_existe.cobrancas.pedidos, [])
        de_outro = conversa(PAGO, cobranca=do_cliente(contacto="99999999-9999-4999-8999-999999999999"))
        de_outro.toca(VER)
        self.assertEqual(de_outro.ecra, nao_existe.ecra)
        self.assertNotIn("Camisa", de_outro.ecra)

    def test_o_dinheiro_que_ja_voltou_nao_tem_comprovativo(self) -> None:
        reembolsada = dict(resposta(), estado="reembolsada", comprovativo=None)
        c = conversa(PAGO, cobranca=do_cliente(reembolsada))
        c.toca(VER)
        self.assertEqual(self.ecra(c), "O seu pedido foi reembolsado.")

    def test_com_o_com_em_baixo_diz_se_e_ha_um_colega(self) -> None:
        for nome, c in (
            ("a consulta", conversa(estados={PAGO.numero_publico: "em_baixo"})),
            ("a leitura", conversa(PAGO, cobranca=enc.EncomendaSemResposta("com_indisponivel"))),
        ):
            with self.subTest(em_baixo=nome):
                c.toca(VER)
                self.assertEqual((self.ecra(c), self.ids(c)), (INDISPONIVEL, [COLEGA]))

    def test_o_titulo_cabe_no_botao(self) -> None:
        self.assertEqual(saida.titulo_do_botao(VER), "Ver comprovativo")

    def test_pedir_o_comprovativo_nao_e_falar_do_papel_do_banco(self) -> None:
        for frase in (
            "quero o comprovativo", "Queria o meu recibo", "me manda o recibo", "envie-me o comprovativo por favor",
            "posso receber o comprovativo?", "preciso de um recibo", "segunda via do comprovativo",
            "onde está o comprovativo?", "não recebi o comprovativo", "Pode enviar-me o comprovativo?",
            "podem mandar o recibo?", "quero os comprovativos", "Boa tarde, manda o recibo",
        ):
            self.assertTrue(pede_o_comprovativo(frase), frase)
        for frase in (
            "enviei o comprovativo", "já mandei o comprovativo", "posso enviar o comprovativo?",
            "vou mandar o comprovativo", "este é o comprovativo", "comprovativo", "quero um livro de recibos",
            "o meu marido já envia o comprovativo", "não recebi o comprovativo do banco",
            "quero comprovativo de residência", "não quero o comprovativo",
            "quero o recibo fiscal", "recebi o comprovativo", "quero a factura",
        ):
            self.assertFalse(pede_o_comprovativo(frase), frase)


class TestALeituraPeloCom(unittest.TestCase):
    def test_a_flag_e_o_registo_chegam_a_leitura(self) -> None:
        class Cliente:
            def chamar(self, *_a):
                return json.loads(json.dumps(resposta(totalMinor="1")))

        avisos: list[str] = []
        porta = enc.EncomendaPeloCom(Cliente(), comprovativo=True, aviso=avisos.append)
        self.assertIsNone(porta.ler(tenant_id=TENANT, order_id=ORDEM, event_id="e").comprovativo)
        self.assertEqual(avisos, ["total_nao_bate"])
        avisos.clear()
        enc.EncomendaPeloCom(Cliente(), aviso=avisos.append).ler(tenant_id=TENANT, order_id=ORDEM, event_id="e")
        self.assertEqual(avisos, [])


if __name__ == "__main__":
    unittest.main()
