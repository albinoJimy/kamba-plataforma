"""KAM-406: a preparacao da encomenda, dita ao cliente.

Os avisos da loja pelo consumidor de eventos real, com a leitura do COM em duplo; e a consulta e o
toque no artigo em falta pelo grafo. As transicoes, o CAS e as faltas na base estao em
`db/tests_entrada/test_preparacao.py`.
"""

from __future__ import annotations

import asyncio
import hashlib
import unittest
import uuid
from dataclasses import replace
from typing import Any

from kamba_agr import escolhas, metricas as m, saida
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.handoff.portas import ConversaPausadaPelaPlataforma, HandoffIndisponivel
from kamba_agr.tls import preparacao as p
from kamba_agr.validador.veredicto import validar
from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada
from kamba_core.id_estavel import id_estavel
from test_consulta_da_encomenda import A, C, Conversa, aberta
from test_eventos import CONTACTO, CONVERSA, EVENTO, TENANT, com_conversa, corpo, envelope_cru
from test_referencia_ao_cliente import (
    ORDEM,
    EncomendaFixa,
    OutboundEspiao,
    envelope_de_paga,
    leitura,
    monta,
)

T = p.TEXTOS_DA_PREPARACAO
FALTA = "7c1f2a9e-0d4b-4e55-9a7c-1b2c3d4e5f61"
PONTO = {
    "id": "1b2c3d4e-5f60-4a7b-8c9d-0e1f2a3b4c5d",
    "nome": "Loja da Mutamba",
    "endereco": "Rua Rainha Ginga 12, Luanda",
    "contactoPublico": "+244999000406",
    "horario": ["08:00-18:00"] * 5 + ["08:00-13:00", ""],
    "prontoDesde": "2026-12-24T10:00:00.000Z",
}
AS_LINHAS_DO_PONTO = (
    "Levantar em: Loja da Mutamba\n"
    "Morada: Rua Rainha Ginga 12, Luanda\n"
    "Horário: segunda a sexta das 08h00 às 18h00; sábado das 08h00 às 13h00; domingo fechado\n"
    "Contacto da loja: +244 999 000 406"
)


A_FALTA: dict[str, Any] = {
    "id": FALTA,
    "pedeReembolso": False,
    "linhas": [{"sku": "PIL-1", "nome": "Pilhas AA 1,5V", "qty": 2, "precoMinor": "50000"}],
}


def do_com(estado: str = "pronta", saidas: tuple[str, ...] | None = None, **mais: Any) -> dict[str, Any]:
    """O campo `preparacao` como o COM o da. Com `saidas`, ha um artigo em falta."""
    falta = None if saidas is None else {**A_FALTA, "saidas": list(saidas)}
    return {"estado": estado, "entregaModo": "levantamento", "ponto": PONTO, "falta": falta, **mais}


def lida(estado_da_encomenda: str = "paga", meio: str | None = None, **preparacao: Any) -> enc.LeituraDaEncomenda:
    return replace(
        leitura(estado_da_encomenda),
        meio_pagamento=meio,
        pago_minor=2_450_000,
        preparacao=p.ler_preparacao(do_com(**preparacao)),
    )


def passo(preparacao: str = "pronta", causa: str = "loja") -> dict[str, Any]:
    return envelope_cru(
        tipo=p.TIPO_DA_PREPARACAO,
        payload={"order_id": ORDEM, "preparacao": preparacao, "causa": causa},
    )


def falta(falta_id: str = FALTA) -> dict[str, Any]:
    return envelope_cru(
        tipo=p.TIPO_DA_FALTA,
        versao=3,
        payload={"order_id": ORDEM, "excepcao": "artigo_em_falta", "falta_id": falta_id},
    )


class Passagens:
    """O `ServicoDeHandoff`, com o que lhe pediram."""

    def __init__(self, erro: Exception | None = None) -> None:
        self.erro = erro
        self.pedidos: list[dict[str, str]] = []

    def abrir(self, **pedido: str) -> str:
        self.pedidos.append(pedido)
        if self.erro is not None:
            raise self.erro
        return "chatwoot-1"


class ComEventos(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()
        self.servidor = com_conversa()
        self.outbound = OutboundEspiao()
        self.passagens = Passagens()

    def entrega(self, envelope: dict[str, Any], resposta: Any, **mais: Any) -> str:
        self.encomendas = EncomendaFixa(resposta)
        consumidor = monta(
            self.servidor,
            encomendas=self.encomendas,
            outbound=self.outbound,
            passagens=self.passagens,
            **mais,
        )
        return asyncio.run(consumidor.entregar(corpo(envelope))).desfecho

    @property
    def enviadas(self) -> list[Any]:
        return [c["notificacao"] for c in self.outbound.chamadas]


class TestOsPassos(ComEventos):
    def test_pronta_diz_onde_e_quando_se_levanta(self) -> None:
        self.assertEqual(self.entrega(passo(), lida()), "aplicado")
        [aviso] = self.enviadas
        self.assertEqual(
            aviso.texto, f"{T['pronto_para_levantar']}\nPedido: K7Q2M9XA\n{AS_LINHAS_DO_PONTO}"
        )
        self.assertEqual((aviso.contact_id, aviso.conversation_id), (CONTACTO, CONVERSA))
        self.assertTrue(aviso.so_na_janela)
        self.assertEqual(aviso.opcoes, ())
        self.assertEqual(self.passagens.pedidos, [])

    def test_pronta_por_pagar_diz_como_se_paga(self) -> None:
        for meio, frase in (("numerario_loja", "paga_ao_levantar"), ("numerario_entrega", "paga_ao_receber")):
            with self.subTest(meio=meio):
                self.setUp()
                self.entrega(passo(), lida("aguarda_pagamento", meio))
                self.assertTrue(self.enviadas[0].texto.endswith(T[frase]))

    def test_pronta_sem_ponto_ou_para_entregar(self) -> None:
        for mais, frase in (
            ({"ponto": None}, "pronto_sem_ponto"),
            ({"ponto": None, "entregaModo": "entrega"}, "pronto_para_entrega"),
        ):
            with self.subTest(frase=frase):
                self.setUp()
                self.entrega(passo(), lida(**mais))
                self.assertEqual(self.enviadas[0].texto, f"{T[frase]}\nPedido: K7Q2M9XA")

    def test_comecada_pela_loja_diz_se_e_pelo_pagamento_nao(self) -> None:
        self.entrega(passo("em_preparacao"), lida(estado="em_preparacao"))
        self.assertEqual(self.enviadas[0].texto, f"{T['a_ser_preparado']}\nPedido: K7Q2M9XA")
        for calado in (passo("em_preparacao", "pagamento"), passo("em_conferencia")):
            with self.subTest(payload=calado["payload"]):
                self.setUp()
                self.assertEqual(self.entrega(calado, lida()), "aplicado")
                self.assertEqual(self.enviadas, [])
                self.assertEqual(self.encomendas.pedidos, [], "um passo calado nao vai ao COM")

    def test_o_que_a_leitura_ja_nao_confirma_cala_se(self) -> None:
        casos = {
            "ja deu outro passo": (passo("em_preparacao"), lida()),
            "cancelada": (passo(), lida("cancelada")),
            "a caminho": (passo(), lida("em_entrega")),
            "a flag do COM desligou-se": (passo(), leitura("paga")),
            "a falta de uma cancelada": (falta(), lida("cancelada", estado="em_preparacao")),
            "a falta que ja pede o reembolso": (
                falta(),
                lida(estado="em_preparacao", falta={**A_FALTA, "saidas": [], "pedeReembolso": True}),
            ),
        }
        for nome, (envelope, resposta) in casos.items():
            with self.subTest(caso=nome):
                self.setUp()
                self.assertEqual(self.entrega(envelope, resposta), "aplicado")
                self.assertEqual((self.enviadas, self.passagens.pedidos), ([], []))

    def test_ja_em_conferencia_o_aviso_de_que_comecou_ainda_vale(self) -> None:
        """A conferencia nao tem aviso: calar o anterior deixava o cliente sem nenhum ate estar pronto."""
        self.entrega(passo("em_preparacao"), lida(estado="em_conferencia"))
        self.assertEqual(self.enviadas[0].texto, f"{T['a_ser_preparado']}\nPedido: K7Q2M9XA")

    def test_repetir_o_evento_nao_avisa_outra_vez(self) -> None:
        self.assertEqual(self.entrega(passo(), lida()), "aplicado")
        self.assertEqual(self.entrega(passo(), lida()), "duplicado")
        self.assertEqual(len(self.enviadas), 1)

    def test_um_aviso_que_falha_repete_se_e_nao_fica_marcado(self) -> None:
        class EmBaixo(OutboundEspiao):
            def notificar(self, **_: Any) -> str:
                raise handlers.ContactoPorResolver("em_baixo")

        self.outbound = EmBaixo()
        with self.assertRaises(EntregaPorRepetir):
            self.entrega(passo(), lida())
        self.assertEqual(self.servidor.consumidos, {})
        self.outbound = OutboundEspiao()
        self.assertEqual(self.entrega(passo(), lida()), "aplicado")
        self.assertEqual(len(self.enviadas), 1)

    def test_o_aviso_de_pago_diz_em_que_ponto_esta(self) -> None:
        for estado, fim in (
            ("em_preparacao", "já está a ser preparado."),
            ("em_conferencia", "já está a ser preparado."),
            ("pronta", "já está pronto."),
        ):
            with self.subTest(estado=estado):
                self.setUp()
                self.entrega(envelope_de_paga(), lida(estado=estado), meios=True)
                self.assertTrue(self.enviadas[0].texto.endswith(f"O pedido está pago, e {fim}"))
        self.setUp()
        self.entrega(envelope_de_paga(), replace(leitura("paga"), pago_minor=2_450_000), meios=True)
        self.assertTrue(self.enviadas[0].texto.endswith("e vamos prepará-lo."))

    def test_um_numero_trocado_nao_sai(self) -> None:
        """A camada 2 so aceita a linha igual a que o COM deu."""
        partes = ("Morada: Rua 13",)
        with self.assertRaises(p.TextoRecusado):
            p._com_facts(lida(), partes, ("Morada: Rua 12",))
        self.assertEqual(p._com_facts(lida(), partes, partes), "Morada: Rua 13")


class TestOArtigoEmFalta(ComEventos):
    LINHAS = f"{T['falta']}\n2 x Pilhas AA 1,5V\nPedido: K7Q2M9XA\n\n"

    def test_so_se_oferece_o_que_a_loja_activou_mais_o_colega(self) -> None:
        for saidas in (("seguir_sem_ele",), ("pedir_reembolso",), ("seguir_sem_ele", "pedir_reembolso")):
            with self.subTest(saidas=saidas):
                self.setUp()
                self.assertEqual(self.entrega(falta(), lida(estado="em_conferencia", saidas=saidas)), "aplicado")
                [aviso] = self.enviadas
                self.assertEqual(aviso.texto, self.LINHAS + T["falta_escolher"])
                self.assertEqual(
                    [o.id for o in aviso.opcoes],
                    [f"falta:{s}:{FALTA}" for s in saidas] + ["falar_com_humano"],
                )
                botoes, lista = aviso.accao()
                self.assertEqual((len(botoes), lista), (len(saidas) + 1, ()))
                self.assertEqual(self.passagens.pedidos, [])

    def test_sem_saidas_activas_passa_a_um_colega_que_fala_primeiro(self) -> None:
        self.assertEqual(self.entrega(falta(), lida(estado="em_preparacao", saidas=())), "aplicado")
        self.assertEqual(self.enviadas, [], "o bot ficava calado numa conversa que ja e do colega")
        [pedido] = self.passagens.pedidos
        self.assertEqual(pedido["mensagem"], self.LINHAS + T["falta_colega"])
        self.assertEqual(pedido["motivo"], "artigo_em_falta")
        self.assertEqual(pedido["resumo"], "Falta um artigo neste pedido. Combine com o cliente o que fazer.\nPedido K7Q2M9XA.")
        self.assertEqual(pedido["handoff_id"], id_estavel("handoff", f"{TENANT}:{CONTACTO}:{EVENTO}"))

    def test_o_hnd_confirma_o_texto_enquanto_a_falta_estiver_aberta(self) -> None:
        """KAM-476: com o Chatwoot em baixo o texto espera, e so sai se ainda for verdade."""
        aberta = lida(estado="em_preparacao", saidas=())
        self.entrega(falta(), aberta)
        [pedido] = self.passagens.pedidos
        self.assertEqual(pedido["event_id"], EVENTO)
        outra = lida(estado="em_preparacao", saidas=("seguir_sem_ele",))
        for agora, vale in ((aberta, True), (lida(estado="em_preparacao"), False), (lida("cancelada"), False), (outra, False)):
            self.assertIs(self.ainda_vale(pedido["mensagem"], agora), vale)
        self.assertIs(self.ainda_vale(pedido["mensagem"] + ".", aberta), False)

    def test_o_texto_de_um_evento_de_outra_loja_ou_que_nao_existe_nao_se_confirma(self) -> None:
        aberta = lida(estado="em_preparacao", saidas=())
        self.entrega(falta(), aberta)
        mensagem = self.passagens.pedidos[0]["mensagem"]
        self.assertIs(self.ainda_vale(mensagem, aberta, tenant_id=str(uuid.uuid4())), False)
        self.assertIs(self.ainda_vale(mensagem, aberta, event_id=str(uuid.uuid4())), False)

    def test_sem_resposta_do_com_nao_se_afirma_nada(self) -> None:
        self.entrega(falta(), lida(estado="em_preparacao", saidas=()))
        with self.assertRaises(enc.EncomendaPorLer):
            self.ainda_vale("x", None, erro=enc.EncomendaPorLer("com_503"))

    def ainda_vale(self, mensagem: str, resposta: Any, erro: Exception | None = None, **mais: str) -> bool:
        self.servidor.arquivo.setdefault(EVENTO, falta())
        consumidor = monta(self.servidor, encomendas=EncomendaFixa(resposta, erro))
        return consumidor.mensagem_ainda_vale(
            **{
                "tenant_id": TENANT,
                "event_id": EVENTO,
                "mensagem_sha256": hashlib.sha256(mensagem.encode()).hexdigest(),
                **mais,
            }
        )

    def test_com_a_janela_fechada_a_conversa_nao_se_passa_as_escuras(self) -> None:
        """A passagem calava o bot, e o cliente nao sabia porque: fica por entregar, com a causa."""
        self.servidor = com_conversa(janela_fechada=True)
        self.assertEqual(self.entrega(falta(), lida(estado="em_preparacao", saidas=())), "para_dlq")
        self.assertEqual((self.enviadas, self.passagens.pedidos), ([], []))
        [entrada] = self.servidor.dlq
        self.assertEqual(entrada["erro"], "sem_template")

    def test_o_hnd_em_baixo_repete_com_a_mesma_passagem(self) -> None:
        self.passagens = Passagens(HandoffIndisponivel("hnd_503"))
        for _ in range(2):
            with self.assertRaises(EntregaPorRepetir):
                self.entrega(falta(), lida(estado="em_preparacao", saidas=()))
        self.assertEqual(len({x["handoff_id"] for x in self.passagens.pedidos}), 1)
        self.assertEqual(self.servidor.consumidos, {})

    def test_a_conversa_pausada_pela_plataforma_ja_tem_aviso(self) -> None:
        self.passagens = Passagens(ConversaPausadaPelaPlataforma("hnd_503"))
        self.assertEqual(self.entrega(falta(), lida(estado="em_preparacao", saidas=())), "aplicado")

    def test_sem_hnd_nenhum_a_entrega_repete_se(self) -> None:
        self.passagens = None
        with self.assertRaises(EntregaPorRepetir):
            self.entrega(falta(), lida(estado="em_preparacao", saidas=()))

    def test_uma_falta_ja_resolvida_cala_se(self) -> None:
        for resposta in (lida(estado="em_preparacao"), leitura("paga")):
            self.setUp()
            self.assertEqual(self.entrega(falta(), resposta), "aplicado")
            self.assertEqual((self.enviadas, self.passagens.pedidos), ([], []))
        self.setUp()
        self.entrega(falta("0" * 8 + FALTA[8:]), lida(estado="em_preparacao", saidas=("seguir_sem_ele",)))
        self.assertEqual(self.enviadas, [], "outra falta do mesmo pedido")

    def test_as_outras_excepcoes_nao_falam_com_o_cliente(self) -> None:
        """A `v1` chega a quem subscreve a `v3`, e nao vai para a fila de mortos."""
        velha = envelope_cru(
            tipo=p.TIPO_DA_FALTA,
            payload={
                "order_id": ORDEM,
                "excepcao": "pagamento_duplicado",
                "evento_pagamento_id": "0192f1c4-7b1e-7d2a-9c3e-5a1f0b6e2d44",
            },
        )
        self.assertEqual(self.entrega(velha, lida()), "aplicado")
        self.assertEqual((self.enviadas, self.passagens.pedidos, self.servidor.dlq), ([], [], []))


class TestALeitura(unittest.TestCase):
    def test_o_que_nao_se_percebe_nao_parte_a_leitura(self) -> None:
        for mau in (None, "pronta", {}, {"estado": "outro"}):
            with self.subTest(corpo=mau):
                self.assertIsNone(p.ler_preparacao(mau))
        for linhas in ([], [{"nome": "Pilhas", "qty": 0}], [{"nome": "", "qty": 1}], ["x"]):
            with self.subTest(linhas=linhas):
                com_falta = do_com(falta={"id": FALTA, "linhas": linhas, "saidas": []})
                self.assertIsNone(p.ler_preparacao(com_falta).falta)

    def test_uma_saida_que_nao_se_conhece_nao_se_oferece(self) -> None:
        self.assertEqual(p.ler_preparacao(do_com(saidas=("trocar", "seguir_sem_ele"))).falta.saidas, ("seguir_sem_ele",))

    def test_o_toque_so_vale_com_a_nossa_forma(self) -> None:
        bom = f"falta:seguir_sem_ele:{FALTA}"
        self.assertEqual(opcao_seleccionada(bom), ("falta:", f"seguir_sem_ele:{FALTA}"))
        for mau in ("falta:", f"falta:{FALTA}", f"falta:trocar:{FALTA}", bom + "0", "falta:seguir_sem_ele:x"):
            with self.subTest(id=mau):
                self.assertIsNone(opcao_seleccionada(mau))
        self.assertIn(saida.PREFIXO_DA_FALTA, escolhas.SO_POR_TOQUE)
        self.assertTrue(all(len(t) <= saida.MAXIMO_DO_TITULO for t in saida.TITULO_DA_SAIDA.values()))

    def test_a_porta_pede_ao_com_a_escolha_do_proprio_contacto(self) -> None:
        class Cliente:
            pedidos: list[Any] = []
            resposta: dict[str, Any] = {"feito": True, "faltaId": FALTA, "numeroPublico": "K7Q2M9XA"}

            def chamar(self, rota: str, ctx: Any, corpo: Any, _tecto: int) -> Any:
                self.pedidos.append((rota, ctx.tenant_id, dict(corpo)))
                return self.resposta

        cliente = Cliente()
        porta = enc.EncomendaPeloCom(cliente)
        pedido = dict(
            tenant_id=TENANT, contact_id=CONTACTO, falta_id=FALTA, saida="seguir_sem_ele", turn_id="wamid.1"
        )
        self.assertEqual(porta.escolher_saida(**pedido), (None, "K7Q2M9XA"))
        self.assertEqual(
            cliente.pedidos,
            [(enc.ROTA_DA_FALTA, TENANT, {"falta_id": FALTA, "contact_id": CONTACTO, "saida": "seguir_sem_ele"})],
        )
        cliente.resposta = {"feito": False, "motivo": "saida_indisponivel"}
        self.assertEqual(porta.escolher_saida(**pedido), ("saida_indisponivel", None))
        cliente.resposta = {}
        with self.assertRaises(enc.EncomendaPorLer):
            porta.escolher_saida(**pedido)


class Escolhas:
    """A porta da leitura e da escolha. `motivo` e a recusa do COM; uma excepcao, o COM em baixo."""

    def __init__(self, resposta: Any = None, motivo: Any = None) -> None:
        self.resposta, self.motivo = resposta, motivo
        self.escolhidas: list[dict[str, str]] = []

    def ler(self, **_: str) -> Any:
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return replace(self.resposta, contact_id="33333333-3333-4333-8333-333333333333")

    def escolher_saida(self, **pedido: str) -> tuple[str | None, str | None]:
        self.escolhidas.append(pedido)
        if isinstance(self.motivo, Exception):
            raise self.motivo
        return self.motivo, None if self.motivo == "falta_desconhecida" else "K7Q2M9XA"


class TestAConsulta(unittest.TestCase):
    PERGUNTA = "como está a minha encomenda?"

    def ve(
        self, resposta: Any, estado: str = "paga", preparacao: str | None = "pronta", **extra: Any
    ) -> Conversa:
        c = Conversa(
            replace(aberta("K7Q2M9XA", estado), preparacao=preparacao),
            encomenda_a_pagar=Escolhas(resposta),
            **extra,
        )
        c.diz(self.PERGUNTA)
        return c

    def test_pronta_mostra_o_ponto_e_o_horario_ao_lado_do_pagamento(self) -> None:
        c = self.ve(lida())
        self.assertTrue(
            c.ecra.endswith(
                "Pedido K7Q2M9XA\nO pagamento do seu pedido está feito.\nTotal: 24 500 Kz\n"
                f"{T['pronto_para_levantar']}\n{AS_LINHAS_DO_PONTO}"
            ),
            c.ecra,
        )
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_pronta_por_pagar_diz_as_duas_coisas(self) -> None:
        c = self.ve(lida("aguarda_pagamento", "numerario_loja"), "aguarda_pagamento")
        self.assertIn("O seu pedido está à espera do pagamento.", c.ecra)
        self.assertTrue(c.ecra.endswith(f"{AS_LINHAS_DO_PONTO}\n{T['paga_ao_levantar']}"), c.ecra)
        self.assertEqual(c.botoes, ("pagar:K7Q2M9XA", "falar_com_humano"))

    def test_em_preparacao_nao_diz_onde_se_levanta(self) -> None:
        for estado in ("em_preparacao", "em_conferencia"):
            with self.subTest(estado=estado):
                c = self.ve(lida(estado=estado), preparacao=estado)
                self.assertTrue(c.ecra.endswith(T["em_preparacao"]), c.ecra)

    def test_o_artigo_em_falta_pergunta_se_outra_vez(self) -> None:
        """A janela pode ter estado fechada quando a loja o registou: quem pergunta ouve-o aqui."""
        c = self.ve(lida(estado="em_preparacao", saidas=("seguir_sem_ele",)), preparacao="em_preparacao")
        self.assertTrue(c.ecra.endswith(f"{T['falta']}\n2 x Pilhas AA 1,5V\n{T['falta_escolher']}"), c.ecra)
        self.assertEqual(c.botoes, (f"falta:seguir_sem_ele:{FALTA}", "falar_com_humano"))
        c = self.ve(lida(estado="em_preparacao", saidas=()), preparacao="em_preparacao")
        self.assertTrue(c.ecra.endswith(T["falta_em_curso"]), c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))
        pedido = {**A_FALTA, "saidas": [], "pedeReembolso": True}
        c = self.ve(lida(estado="em_preparacao", falta=pedido), preparacao="em_preparacao")
        self.assertTrue(c.ecra.endswith(T["reembolso_pedido"]), c.ecra)
        self.assertNotIn(T["falta"], c.ecra)

    def test_quem_escreve_a_saida_ve_os_botoes_outra_vez_e_nada_se_regista(self) -> None:
        for escrito in (
            "sem ele", "Seguir sem ele", "pode seguir sem isso", "mandem o resto sem ele", "Pedir reembolso",
            "quero o reembolso", "quero o meu dinheiro", "devolvam o dinheiro", "quero o dinheiro de volta por favor", "o segundo",
        ):
            with self.subTest(escrito=escrito):
                saidas = ("seguir_sem_ele", "pedir_reembolso")
                c = self.ve(lida(estado="em_preparacao", saidas=saidas), preparacao="em_preparacao", tradutor=True)
                antes = c.botoes
                self.assertEqual(len(antes), 3)
                c.diz(escrito)
                self.assertEqual(tuple(b["id"] for b in c.botoes), antes)
                self.assertIn("Para escolher, toque numa destas opções.", c.ecra)
                self.assertEqual(c.deps.encomenda_a_pagar.escolhidas, [])

    def test_uma_frase_com_outro_assunto_nao_e_uma_saida(self) -> None:
        ids = (f"falta:seguir_sem_ele:{FALTA}",)
        for frase in ("quero pilhas", "sem ele nao quero", "tem dinheiro trocado", "quanto custa o dinheiro", ""):
            with self.subTest(frase=frase):
                self.assertFalse(p.escreveu_uma_saida(ids, frase))
        self.assertFalse(p.escreveu_uma_saida(("falar_com_humano",), "sem ele"))

    def test_sem_a_leitura_fica_o_estado_do_pagamento(self) -> None:
        for resposta in (enc.EncomendaPorLer("x"), leitura("paga")):
            c = self.ve(resposta)
            self.assertTrue(c.ecra.endswith("Total: 24 500 Kz"), c.ecra)

    def test_a_caminho_ja_nao_se_fala_da_preparacao(self) -> None:
        c = self.ve(lida("em_entrega"), "em_entrega")
        self.assertTrue(c.ecra.endswith("Total: 24 500 Kz"), c.ecra)

    def test_a_lista_diz_a_preparacao_e_o_pagamento(self) -> None:
        c = Conversa(
            replace(A, preparacao="pronta"), replace(C, preparacao="em_conferencia"), aberta("ZZZZZZZ1", "paga")
        )
        c.diz(self.PERGUNTA)
        self.assertEqual(
            [linha.get("descricao") for linha in c.lista[:3]],
            [
                "Pronto, à espera do pagamento · 24 500 Kz",
                "Em preparação, pago · 24 500 Kz",
                "Pago · 24 500 Kz",
            ],
        )


class TestOToque(unittest.TestCase):
    def toca(self, motivo: Any = None, valor: str = "seguir_sem_ele") -> Conversa:
        self.porta = Escolhas(lida(), motivo)
        c = Conversa(A, encomenda_a_pagar=self.porta)
        c.toca(f"falta:{valor}:{FALTA}")
        return c

    def test_cada_escolha_regista_se_e_diz_o_que_acontece(self) -> None:
        for valor, frase in (("seguir_sem_ele", "segue_sem_ele"), ("pedir_reembolso", "reembolso_pedido")):
            with self.subTest(saida=valor):
                c = self.toca(valor=valor)
                self.assertTrue(c.ecra.endswith(f"{T[frase]}\nPedido: K7Q2M9XA"), c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))
                [pedido] = self.porta.escolhidas
                self.assertEqual((pedido["falta_id"], pedido["saida"]), (FALTA, valor))
                self.assertEqual(pedido["contact_id"], "33333333-3333-4333-8333-333333333333")

    def test_uma_recusa_ou_uma_avaria_nunca_diz_que_ficou_registado(self) -> None:
        for motivo, frase in (
            ("falta_ja_resolvida", "ja_resolvida"),
            ("saida_indisponivel", "saida_indisponivel"),
            ("falta_desconhecida", "saida_indisponivel"),
            (enc.EncomendaPorLer("com_NOT_IMPLEMENTED"), "por_registar"),
        ):
            with self.subTest(motivo=motivo):
                c = self.toca(motivo)
                com_pedido = motivo in ("falta_ja_resolvida", "saida_indisponivel")
                dito = T[frase]
                if com_pedido:
                    # Uma pergunta fica no fim: o «sim» responde a ela (KAM-480).
                    pedido = "Pedido: K7Q2M9XA"
                    dito = f"{pedido}\n{dito}" if dito.endswith("?") else f"{dito}\n{pedido}"
                self.assertTrue(c.ecra.endswith(dito), c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_o_sim_a_uma_opcao_que_ja_nao_ha_leva_a_um_colega(self) -> None:
        """KAM-480. A pergunta e a ultima linha: com o pedido a seguir, o «sim» nao respondia a nada."""
        c = self.toca("saida_indisponivel")
        self.assertIsNotNone(c.diz("sim").get("handoff"))

    def test_com_o_modelo_em_baixo_o_toque_serve_se_na_mesma(self) -> None:
        self.porta = Escolhas(lida())
        c = Conversa(A, encomenda_a_pagar=self.porta)
        c.diz("", "interactive", botao=f"falta:seguir_sem_ele:{FALTA}", degradado={"motivo": "disjuntor"})
        self.assertEqual(len(self.porta.escolhidas), 1)

    def test_os_textos_fixos_nao_levam_numeros(self) -> None:
        for nome, texto in T.items():
            with self.subTest(texto=nome):
                self.assertTrue(validar(texto, ()).ok)
                self.assertNotRegex(texto, r"\d")


if __name__ == "__main__":
    unittest.main()
