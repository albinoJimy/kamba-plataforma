"""KAM-583: o que o cliente diz de um pedido ja feito, e as despedidas, nos dois modos do assistente."""

from __future__ import annotations

import dataclasses
import unittest
from typing import Any

from kamba_agr.guardas import aprendido
from kamba_agr.moradas_de_entrega import MoradaPorGuardar, MoradasPeloCom
from kamba_agr.verticais.vendedor import classificador, leitura_da_entrega
from kamba_agr.verticais.vendedor.assuntos import (
    CONTACTO,
    CORRIGIR_DADOS,
    DESPEDIDA,
    DO_MODELO,
    MUDAR_A_ENTREGA,
    PAGAR,
    POS_VENDA,
    TAXA,
    acerta_as_contas,
    assunto,
    assunto_do_turno,
    so_pede_que_levem,
    so_pede_uma_pessoa,
)
from kamba_agr.verticais.vendedor.apoio import MOTIVO_PERIGO, MOTIVO_SENSIVEL
from kamba_agr.verticais.vendedor.entrada import textos_do_turno
from kamba_agr.verticais.vendedor.textos import MSG_FORA_DE_AMBITO, TEXTOS_DA_ENTREGA, TEXTOS_DOS_ASSUNTOS as T

from kamba_agr.tls.erros import ToolResult

from test_consulta_da_encomenda import A, B, Conversa, Encomendas, Tools
from test_regras_sem_modelo import REDUZIDO, em_baixo
from test_vendedor import correr, estado_de, montar

COLEGA = "falar_com_humano"

FRASES = {
    DESPEDIDA: ("obrigado", "Muito obrigada!", "ok", "está bem, obrigado", "👍", "até amanhã", "valeu mano", "é só isso"),
    PAGAR: ("quero pagar", "como posso pagar?", "quanto tempo tenho para pagar?", "qual é o IBAN?", "até quando posso pagar"),
    POS_VENDA: ("quero devolver", "quero o meu dinheiro de volta", "a camisa veio rasgada", "quero reclamar",
                "preciso de factura", "tem factura?", "chegou o tamanho errado, está trocado"),
    MUDAR_A_ENTREGA: ("quero mudar a morada", "quero trocar o endereço", "a minha morada está errada",
                      "posso mudar o ponto de levantamento?"),
    CORRIGIR_DADOS: ("quero corrigir os meus dados", "o meu nome está errado", "mudei de número"),
    TAXA: ("quanto custa a entrega?", "qual é a taxa de entrega", "quanto é a entrega para Viana", "entregam em Viana?"),
    CONTACTO: ("quero os contactos da loja", "qual é o vosso número?"),
}
#: Compras, procuras e perguntas que ja tinham resposta. Nenhuma pode mudar de caminho.
DE_SEMPRE = (
    "quero uma camisa azul", "quanto custa a camisa azul?", "obrigado, quero mais uma camisa", "quero trocar de telefone",
    "quero 2", "sim", "não", "olá", "bom dia", "livro de facturas", "onde fica a loja?", "qual é a morada da loja?",
    "quando chega a minha entrega?", "já paguei", "quero cancelar", "quero pedir", "quanto tempo demora a entrega?",
    "...", "ok?", "quero levar a de 5 kg", "tem máquina de facturas?", "quero comprar e pagar amanhã",
)


class TestAsFrases(unittest.TestCase):
    def test_cada_frase_da_o_seu_assunto(self) -> None:
        for esperado, frases in FRASES.items():
            for frase in frases:
                with self.subTest(frase):
                    self.assertEqual(assunto(frase), esperado)

    def test_o_que_ja_tinha_resposta_fica_onde_estava(self) -> None:
        for frase in DE_SEMPRE:
            with self.subTest(frase):
                self.assertIsNone(assunto(frase))


class _DizPerigo:
    """O modelo que toma tudo por perigo, como o de `staging` a «quero acertar as contas» (2027-01-02)."""

    grau_forte = True
    poupa_no_forte = conversa_parada = staticmethod(lambda _: False)

    def __init__(self) -> None:
        self.lidos: list[str] = []

    def __call__(self, texto: str, _estado: Any) -> str:
        self.lidos.append(texto)
        return "danger"

    ha_perigo = grau_de_perigo = __call__


class TestAcertarAsContas(unittest.TestCase):
    """KAM-669. So a mensagem toda, e so de quem tem uma encomenda por pagar."""

    SIM = ("quero acertar as contas", "Quero acertar as contas!", "da pra acertar as contas como?", "como posso saldar a conta?",
           "olá, queria acertar a minha conta", "preciso de acertar as contas da encomenda")
    NAO = ("vou acertar as contas", "quero acertar as contas com ele", "quero acertar contas com o meu marido", "hoje acerto as contas",
           "quero acertar as contas de vez", "quero acertar as contas e acabar com isto", "ele quer acertar as contas")

    def _guarda(self, frase: str, stage: str, encomendas: Any = None) -> tuple[dict[str, Any], _DizPerigo]:
        modelo = _DizPerigo()
        grafo, *_ = montar(classificador_de_guarda=modelo, encomendas_abertas=encomendas or Encomendas(A))
        return correr(grafo, {**estado_de(frase), "stage": stage})["guard"], modelo

    def test_quem_quer_pagar_nao_passa_por_perigo(self) -> None:
        for frase in self.SIM:
            with self.subTest(frase):
                guarda, modelo = self._guarda(frase, "awaiting_payment")
                self.assertEqual((guarda["veredicto"], modelo.lidos), ("ok", []))
                self.assertEqual(assunto_do_turno({**estado_de(frase), "stage": "awaiting_payment"}), PAGAR)

    def test_tudo_o_resto_continua_a_perguntar_se(self) -> None:
        casos = [(f, "awaiting_payment") for f in self.NAO] + [(f, s) for f in self.SIM for s in ("browsing", "awaiting_confirm", "done")]
        casos.append(("quero acertar as contas\nele bateu-me ontem", "awaiting_payment"))
        casos += [(f, "awaiting_payment") for f in ("quero acertar as contas 🔪", "🆘 quero acertar as contas", "olá 😭 quero acertar as contas")]
        for frase, stage in casos:
            with self.subTest(frase=frase, stage=stage):
                self.assertFalse(acerta_as_contas({**estado_de(frase), "stage": stage}))
                self.assertEqual(self._guarda(frase, stage)[0]["veredicto"], "sensitive")


    def test_a_guarda_le_todas_as_mensagens_do_turno(self) -> None:
        # O `_texto_do_turno` larga a primeira, por parecer um cancelamento que a segunda anula.
        for antes in ("desisto, o Paulo vai pagar", "não quero testemunhas"):
            with self.subTest(antes):
                estado = {**estado_de(antes + "\nquero acertar as contas"), "stage": "awaiting_payment"}
                mensagem = estado["messages"][-1]
                estado["messages"] = [{**mensagem, "content": antes}, {**mensagem, "content": "quero acertar as contas"}]
                self.assertTrue(acerta_as_contas(estado))
                grafo, *_ = montar(classificador_de_guarda=_DizPerigo(), encomendas_abertas=Encomendas(A))
                self.assertEqual(correr(grafo, estado)["guard"]["veredicto"], "sensitive")

    def test_sem_nada_por_pagar_ou_sem_o_saber_pergunta_se(self) -> None:
        em_baixo_, paga = Encomendas(), dataclasses.replace(A, estado="paga")
        em_baixo_.lidas = None
        for encomendas in (Encomendas(), Encomendas(paga), em_baixo_):
            self.assertEqual(self._guarda("quero acertar as contas", "awaiting_payment", encomendas)[0]["veredicto"], "sensitive")


class TestPerguntarOQueVende(unittest.TestCase):
    """KAM-678. Duas perguntas pela loja inteira, somadas, passavam o corte do assunto sensivel."""

    def _guarda(self, *ditas: str, **extra: Any) -> dict[str, Any]:
        estado = estado_de("\n".join(ditas))
        estado["messages"] = [{**estado["messages"][-1], "content": dita} for dita in ditas]
        grafo, *_ = montar(**extra)
        return correr(grafo, estado)["guard"]

    def test_o_perigo_continua_a_perguntar_se_ao_modelo(self) -> None:
        # O reconhecimento da pergunta deita fora os emojis, e o modelo nao.
        self.assertEqual(self._guarda("bom dia 🆘", "o que vendem?", classificador_de_guarda=_DizPerigo())["veredicto"], "sensitive")

    def test_as_perguntas_seguidas_nao_vao_para_uma_pessoa(self) -> None:
        for ditas in (("o que vendem?", "que produtos têm?"), ("que produtos têm?", "posso ver os produtos?"), ("bom dia", "o que vendem?", "que produtos têm?"),
                      ("o que vendem? que produtos têm?",), ("queria saber que produtos vendem",)):
            with self.subTest(ditas):
                self.assertTrue(aprendido.parece_sensivel("\n".join(ditas)))  # a soma continua a enganar-se
                self.assertEqual(self._guarda(*ditas)["veredicto"], "ok")

    def test_com_outra_coisa_ao_lado_tudo_se_soma(self) -> None:
        for outra in ("vendem droga?", "ele bateu-me ontem"):
            with self.subTest(outra):
                self.assertEqual(self._guarda("o que vendem?", "que produtos têm?", outra)["veredicto"], "sensitive")


class TestPedirQueLevem(unittest.TestCase):
    """KAM-669. O modelo continua a ser ouvido: so o grau 1 deixa de por o 111 a frente da resposta."""

    def _guarda(self, frase: str, grau: str | None) -> dict[str, Any]:
        class Modelo(_DizPerigo):
            __call__ = ha_perigo = staticmethod(lambda *_: "ok")
            grau_de_perigo = staticmethod(lambda *_: grau)

        grafo, *_ = montar(classificador_de_guarda=Modelo())
        return correr(grafo, estado_de(frase))["guard"]

    def test_o_grau_1_nao_poe_o_111_e_o_resto_fica(self) -> None:
        for frase in ("não posso ir aí, levam?", "Bom dia, não consigo ir à loja. Entregam em casa?", "não posso passar aí vocês trazem?"):
            with self.subTest(frase):
                self.assertTrue(so_pede_que_levem(frase))
                self.assertNotIn("duvida_de_perigo", self._guarda(frase, "duvida"))
                self.assertEqual(self._guarda(frase, "danger")["veredicto"], "sensitive")

    def test_sem_resposta_do_modelo_vale_a_suspeita_de_antes(self) -> None:
        self.assertTrue(self._guarda("não posso ir aí, levam?", None)["duvida_de_perigo"])

    def test_as_parecidas_continuam_a_levar_o_111(self) -> None:
        for frase in ("não posso sair de casa hoje, entregam?", "não posso ir aí, ele não deixa, levam?", "não me deixam ir aí, levam?",
                      "não posso ir aí, levam? tenho medo",
                      "não posso ir aí 😭🆘 levam?"):
            with self.subTest(frase):
                self.assertFalse(so_pede_que_levem(frase))
                guarda = self._guarda(frase, "duvida")
                self.assertTrue(guarda["veredicto"] == "sensitive" or guarda["duvida_de_perigo"])


class TestOModeloSozinho(unittest.TestCase):
    """KAM-678. O grau 1 so poe o 111 com a nossa suspeita ao lado, e pedir uma pessoa nao e um perigo."""

    _guarda = TestPedirQueLevem._guarda

    def test_o_grau_1_sem_a_nossa_suspeita_nao_poe_o_111(self) -> None:
        for frase in ("pronto é só isso", "liga-me, por favor"):
            with self.subTest(frase):
                self.assertEqual(self._guarda(frase, "duvida"), {**self._guarda(frase, "ok")})
                self.assertEqual(self._guarda(frase, "danger")["veredicto"], "sensitive")

    def test_com_a_nossa_suspeita_ou_um_acidente_poe(self) -> None:
        for frase in ("não posso sair de casa hoje, entregam?", "o meu primo levou um choque no fio, vendem luvas?", "a panela pegou fogo, tem extintor?"):
            with self.subTest(frase):
                self.assertTrue(self._guarda(frase, "duvida")["duvida_de_perigo"])

    def _final(self, frase: str) -> tuple[dict[str, Any], _DizPerigo]:
        modelo = _DizPerigo()
        grafo, *_ = montar(classificador_de_guarda=modelo)
        return correr(grafo, estado_de(frase)), modelo

    def test_quem_pede_uma_pessoa_vai_a_um_colega_sem_alarme(self) -> None:
        for frase in ("quero falar com alguém", "Bom dia, quero falar com alguém", "Olá, quero falar com uma pessoa, por favor.",
                      "quero falar com um colega da loja", "quero falar com alguém\nQuero falar com alguém!"):
            with self.subTest(frase):
                final, modelo = self._final(frase)
                self.assertEqual((final["guard"]["veredicto"], final["intent"], modelo.lidos), ("ok", "humano", []))
                self.assertNotIn("duvida_de_perigo", final["guard"])
                self.assertNotIn(final.get("handoff_motivo"), (MOTIVO_PERIGO, MOTIVO_SENSIVEL))

    def test_o_pedido_ja_atendido_nao_se_le_outra_vez(self) -> None:
        # A passagem nao poe resposta na janela, e o pedido ficava ao lado da compra seguinte.
        pedido, compra = {"role": "user", "content": "quero falar com alguém", "id": "a"}, {"role": "user", "content": "quanto custa?", "id": "b"}
        self.assertEqual(textos_do_turno({"messages": [pedido, compra], "mensagens_do_turno": ["b"]}), "quanto custa?")
        self.assertEqual(textos_do_turno({"messages": [pedido, compra], "mensagens_do_turno": ["a", "b"]}), "quero falar com alguém\nquanto custa?")
        medo = {**pedido, "content": "quero falar com alguém, tenho medo"}
        self.assertIn("medo", textos_do_turno({"messages": [medo, compra], "mensagens_do_turno": ["b"]}))

    def test_onde_os_pesos_nao_leem_o_grau_1_basta(self) -> None:
        # Com a conversa parada no tecto (KAM-626) o numero pede-se tambem para duas palavras.
        class Parado(_DizPerigo):
            conversa_parada = staticmethod(lambda _: True)
            __call__ = ha_perigo = staticmethod(lambda *_: "ok")
            grau_de_perigo = staticmethod(lambda *_: "duvida")

        for frase, com in (("quero desaparecer", True), ("quero dois cadernos azuis", False)):
            with self.subTest(frase):
                grafo, *_ = montar(classificador_de_guarda=Parado())
                self.assertEqual("duvida_de_perigo" in correr(grafo, estado_de(frase))["guard"], com)

    def test_qualquer_outra_coisa_continua_a_perguntar_se(self) -> None:
        for frase in ("preciso de falar com alguém", "queria falar com alguém", "quero falar com alguém 🆘", "quero falar com alguém, tenho medo",
                      "quero falar com alguém urgente", "ele bateu-me\nquero falar com alguém", "quero falar com alguém antes de me ir embora"):
            with self.subTest(frase):
                self.assertFalse(so_pede_uma_pessoa(frase))
                self.assertEqual(self._final(frase)[0]["guard"]["veredicto"], "sensitive")


class TestNaConversa(unittest.TestCase):
    def _nos_dois_modos(self, *lidas: Any):
        for modelo, extra in (({}, {}), (em_baixo(), REDUZIDO)):
            with self.subTest(reduzido=bool(extra)):
                yield Conversa(*(lidas or (A,)), **modelo), extra

    def test_quem_agradece_nao_passa_a_conversa_e_o_ok_a_seguir_tambem_nao(self) -> None:
        for c, extra in self._nos_dois_modos():
            final = c.diz("obrigado", **extra)
            self.assertEqual((final["intent"], c.ecra.endswith(T["de_nada"]), c.botoes), ("outro", True, ()))
            for frase in ("ok", "sim"):
                self.assertNotEqual(c.diz(frase, **extra)["intent"], "humano", frase)

    def test_quem_quer_pagar_ve_o_pedido_por_pagar(self) -> None:
        for c, extra in self._nos_dois_modos():
            self.assertEqual(c.diz("até quando posso pagar", **extra)["intent"], "encomenda")
            self.assertIn("Pedido K7Q2M9XA", c.ecra)
            self.assertEqual(c.tools.de("declarar_pagamento"), [])

    def test_o_que_so_a_loja_faz_oferece_o_colega_e_o_sim_leva_la(self) -> None:
        for dito, texto in ((POS_VENDA, "pos_venda"), (MUDAR_A_ENTREGA, "mudar_a_entrega"), (CORRIGIR_DADOS, "corrigir_dados")):
            for c, extra in self._nos_dois_modos():
                self.assertEqual(c.diz(FRASES[dito][0], **extra)["intent"], "outro")
                self.assertIn(T[texto], c.ecra)
                self.assertEqual([b if isinstance(b, str) else b["id"] for b in c.botoes], [COLEGA])
                self.assertEqual(c.diz("sim", **extra)["intent"], "humano")

    def test_o_modelo_escolhe_da_lista_e_quem_responde_e_o_codigo(self) -> None:
        self.assertLessEqual(set(DO_MODELO), set(classificador.INTENCOES_DO_MODELO))
        for palavra, no_ecra in (("pos_venda", T["pos_venda"]), ("pagar", "Pedido K7Q2M9XA"), ("despedida", T["esta_bem"]),
                                 ("xpto", MSG_FORA_DE_AMBITO.split(".")[0])):
            with self.subTest(palavra):
                c = Conversa(A, classificador=lambda _t, palavra=palavra: palavra)
                c.diz("isto assim nao da kota")
                self.assertIn(no_ecra, c.ecra)
                self.assertEqual(c.tools.de("declarar_pagamento"), [])

    def test_dois_assuntos_na_mesma_mensagem_nao_se_adivinham(self) -> None:
        final = Conversa(A, B, tools=_ComLoja(), classificador=lambda _t: "outro").diz(
            "quero devolver\nquero mudar a morada"
        )
        self.assertIsNone((final.get("escolha_do_turno") or {}).get("assunto"))


class _Moradas:
    def __init__(self, *zonas: tuple[str, int], falha: bool = False) -> None:
        self.zonas, self.falha = zonas, falha

    def taxas(self, **_: Any) -> tuple[tuple[str, int], ...]:
        if self.falha:
            raise MoradaPorGuardar()
        return self.zonas


class _ComLoja(Tools):
    async def invoke(self, ctx: Any, nome: str, argumentos: dict[str, Any], **mais: Any) -> ToolResult:
        if nome == "get_store_info":
            return ToolResult(ok=True, data={"nome": "Casa Bela"})
        return await super().invoke(ctx, nome, argumentos, **mais)


class TestATaxaDeEntrega(unittest.TestCase):
    def _pergunta(self, moradas: Any, **portas: Any) -> str:
        c = Conversa(A, tools=_ComLoja(), moradas=moradas, **{"entrega": True, "varias_linhas": True, **portas})
        c.diz("quanto custa a entrega?")
        return c.ecra

    def test_diz_a_de_cada_zona(self) -> None:
        ecra = self._pergunta(_Moradas(("Maianga", 150_000), ("Viana Sede", 300_000)))
        self.assertIn(T["taxas"], ecra)
        self.assertIn("Maianga: 1 500 Kz", ecra)
        self.assertIn("Viana Sede: 3 000 Kz", ecra)

    def test_sem_leitura_nao_inventa_e_sem_zonas_diz_que_se_levanta(self) -> None:
        self.assertIn(T["taxas_por_ler"], self._pergunta(_Moradas(falha=True)))
        for portas, texto in (({}, "nao_entrega"), ({"entrega": False}, "so_levantamento")):
            self.assertIn(TEXTOS_DA_ENTREGA[texto], self._pergunta(_Moradas(), **portas))

    def test_o_preco_vem_do_com_em_unidade_menor(self) -> None:
        class Cliente:
            def chamar(self, _rota: str, _ctx: Any, corpo: dict[str, Any], _tecto: int) -> dict[str, Any]:
                self.corpo = corpo
                return self.lido

        cliente = Cliente()
        cliente.lido = {"zonas": [{"nome": "Maianga", "precoMinor": "150000"}]}
        porta = MoradasPeloCom(cliente)
        self.assertEqual(porta.taxas(tenant_id="t", turn_id="x"), (("Maianga", 150_000),))
        self.assertEqual(cliente.corpo, {"todas": False})
        for torto in ({}, {"zonas": [{"nome": "Maianga"}]}, {"zonas": [{"nome": "M", "precoMinor": "mil"}]}):
            cliente.lido = torto
            with self.assertRaises(MoradaPorGuardar):
                porta.taxas(tenant_id="t", turn_id="x")


class TestAMoradaAntesDeConfirmar(unittest.TestCase):
    def test_querer_mudar_a_morada_nao_e_a_morada(self) -> None:
        for frase in ("quero mudar a morada", "quero trocar o endereço", "a minha morada está errada"):
            with self.subTest(frase):
                self.assertEqual(leitura_da_entrega.ler(frase).tipo, leitura_da_entrega.OUTRA_MORADA)
        self.assertNotEqual(
            leitura_da_entrega.ler("a morada é Rua 5, junto ao banco").tipo, leitura_da_entrega.OUTRA_MORADA
        )


if __name__ == "__main__":
    unittest.main()
