"""KAM-394: o nome, o numero e os outros dados do cliente, pedidos antes da encomenda.

As conversas correm no grafo inteiro, com o COM do `test_carrinho_de_varias_linhas` e as tres
rotas dos dados. O que o cliente escreve passa pelo `_tirar_os_dados` do proprio `turno.py`. O
outro lado mede-se em `db/tests_entrada/test_dados_do_cliente.py`, contra a base e o `server.ts`.
"""

from __future__ import annotations

import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import test_com
from kamba_agr.dados_do_cliente import (
    CAMPOS,
    MARCA_DOS_DADOS,
    TEXTOS_POR_GUARDAR,
    DadosDoCliente,
    DadosPorTratar,
)
from kamba_agr.guardas.entrada import mensagem_do_cliente
from kamba_agr.guardas.saida import veredicto_de_saida
from kamba_agr.moradas_de_entrega import MORADAS_POR_GUARDAR
from kamba_agr.saida import (
    BOTAO_APAGAR_DADOS,
    BOTAO_ESTE_NUMERO,
    BOTAO_NAO_APAGAR_DADOS,
    BOTAO_OUTRO_NUMERO,
    MARCA_DA_COPIA,
    PREFIXO_DE_SALTAR,
    titulo_do_botao,
)
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.turno import ExecutorDeTurnos
from kamba_agr.verticais.vendedor.entrega import separar_a_morada
from kamba_agr.verticais.vendedor.identificacao import (
    OUTRO_NUMERO,
    PRAZO_DA_PERGUNTA_S,
    ler_resposta,
    separar,
)
from kamba_agr.verticais.vendedor.textos import BOTAO_HUMANO, TEXTOS_DOS_DADOS
from kamba_core.direitos import PedidoEmCurso
from test_carrinho_de_varias_linhas import CAMISA, ComDaLoja, ComVariasLinhas, _loja

FALTA = "/internal/customer-details"
GUARDAR = "/internal/save-customer-detail"
APAGAR = "/internal/delete-customer-details"
CRIAR = "/internal/create-order"
NOME, NIF, EMAIL = "Zuleica Ndembo", "5417032198", "zuleica@exemplo.ao"
T = TEXTOS_DOS_DADOS
#: Os microssegundos de uma hora e os UUID mudam a cada corrida e podem calhar num telefone de
#: ensaio: um `13:20:38.999111Z` deu «999111» por exposto a 2026-12-25. Tiram-se antes de procurar.
SEM_ACASO = re.compile(
    r"(?<=\d\d:\d\d:\d\d)\.\d+|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"
)


class ComDosDados(ComDaLoja):
    """O `ComDaLoja` com as tres rotas, pelas regras do `clientes/dados.ts`."""

    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.pede = ["nome", "numero"]
        self.ficha: dict[str, tuple[str, str | None]] = {}
        self.escritas: list[tuple[str, str, str | None]] = []
        self.caidas: set[str] = set()

    def quantas(self, rota: str) -> int:
        return sum(p["rota"] == rota for p in self.pedidos)

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota in self.caidas:
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_DOWN"})
        if rota not in (FALTA, GUARDAR, APAGAR):
            return super().transporte(url, cabecalhos, corpo, timeout)
        self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
        if rota == FALTA:
            valor: Any = {"falta": [c for c in CAMPOS if c in self.pede and c not in self.ficha]}
        elif rota == GUARDAR:
            dado = (corpo["campo"], corpo["resposta"], corpo.get("valor"))
            serve = dado[2] != "Nome Que Nao Serve"
            if serve:
                self.escritas.append(dado)
                self.ficha[dado[0]] = dado[1:]
            valor = {"guardado": serve}
        else:
            so = corpo.get("so_observacoes")
            idas = [c for c in self.ficha if not so or c == "observacoes"]
            for campo in idas:
                del self.ficha[campo]
            valor = {"apagados": len(idas)}
        return RespostaDoCom(200, {"tipo": "ok", "valor": valor})


class _ClienteDaConversa:
    """O cliente do COM desta conversa, que so nasce depois da porta."""

    def __init__(self, caso: ComDados) -> None:
        self.caso = caso

    def chamar(self, *args: Any) -> Any:
        return self.caso.com.cliente().chamar(*args)


def pelo_turno(
    conversa: Any, id_do_lote: str, textos: tuple[str, ...], *, dados: Any, morada: Any, **troca: Any
) -> dict[str, Any]:
    """Um turno de texto com o que o `turno.py` faz antes do grafo: tirar os dados e a morada."""
    entrada = conversa.entrada(**troca)
    ids = [f"{id_do_lote}_{i}" for i in range(len(textos))]
    executor = SimpleNamespace(_separar_dados=dados, _separar_morada=morada)

    async def correr() -> dict[str, Any]:
        janela, por_guardar, moradas = await ExecutorDeTurnos._tirar_os_dados(
            executor, conversa.grafo, conversa.config, entrada["turn_id"],  # type: ignore[arg-type]
            [mensagem_do_cliente(t, i) for t, i in zip(textos, ids, strict=True)], list(textos),
        )
        entrada["messages"], entrada["mensagens_do_turno"] = janela, tuple(ids)
        marcas = TEXTOS_POR_GUARDAR.set(por_guardar), MORADAS_POR_GUARDAR.set(moradas)
        try:
            return await conversa.grafo.ainvoke(entrada, conversa.config)
        finally:
            TEXTOS_POR_GUARDAR.reset(marcas[0])
            MORADAS_POR_GUARDAR.reset(marcas[1])

    return asyncio.run(correr())


class ComDados(ComVariasLinhas):
    COM = ComDosDados
    COPIA = False

    def setUp(self) -> None:
        self.registados: list[str] = []
        self.pedidos_de_eliminacao = 0
        self.vezes = 0
        base = mock.patch("kamba_agr.dados_do_cliente.com_tenant", self._com_tenant)
        base.start()
        self.addCleanup(base.stop)
        super().setUp()

    def _com_tenant(self, abrir: Any, tenant_id: str, accao: Any) -> None:
        self.pedidos_de_eliminacao += 1

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        porta = DadosDoCliente(
            _ClienteDaConversa(self), abrir_ligacao=lambda: None, aviso=self.registados.append, com_copia=self.COPIA
        )
        super().nova_conversa(produtos, **{"dados_do_cliente": porta, **portas})

    def lote(self, *textos: str, **troca: Any) -> dict[str, Any]:
        """Um turno de texto pelo caminho do `turno.py`, que tira os dados da janela."""
        self.vezes += 1
        c = self.conversa
        antes = len(c.saida.enviadas)
        final = pelo_turno(
            c, f"m{self.vezes}", textos,
            dados=(lambda g, t, x: separar(g, t, x, c.relogio())) if self.ligada else None,
            morada=separar_a_morada if self.PORTAS.get("entrega") else None,
            **troca,
        )
        self.assertEqual(len(c.saida.enviadas), antes + 1, "I1: cada turno leva uma mensagem")
        self.assertTrue(final["draft"].get("ok"), final["draft"])
        return final

    ligada = True

    def escreve(self, texto: str) -> dict[str, Any]:
        return self.lote(texto)

    def confirmar(self) -> None:
        """Um carrinho: com tudo sabido toca-se no «Confirmar»; senao a pergunta ja vem por baixo dele (KAM-673)."""
        self.diz("quero comprar uma camisa azul")
        botao = next((b for b in self.botoes if titulo_do_botao(b) == "Confirmar"), None)
        if botao is not None:
            self.toca(botao)

    async def _historia(self) -> str:
        c = self.conversa
        return repr([(e.values, e.metadata) async for e in c.grafo.aget_state_history(c.config)])

    def saidas(self) -> tuple[str, str, str]:
        """O «Mudar carrinho», o «Cancelar» e o colega, por baixo de uma pergunta de texto livre (KAM-673)."""
        return (self.botoes[0] if self.botoes[0].startswith("cart:mudar:") else "", "cancelar", BOTAO_HUMANO)

    @property
    def encomendas(self) -> int:
        return self.com.quantas(CRIAR)


class TestAntesDaEncomenda(ComDados):
    def test_caminho_feliz_pede_o_nome_confirma_o_numero_e_so_o_toque_encomenda(self) -> None:
        self.confirmar()
        self.assertEqual((self.texto.splitlines()[-1], self.encomendas), (T["nome"], 0))
        self.escreve(NOME)
        self.assertEqual(self.texto, T["numero"])
        self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Usar este número", "Outro número", "Mudar carrinho"])
        final = self.toca(BOTAO_ESTE_NUMERO)
        self.assertTrue(self.texto.startswith(T["completos"]), self.texto)
        self.assertIn("Total:", self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.encomendas, 0)
        self.assertEqual(self.com.escritas, [("nome", "dado", NOME), ("numero", "whatsapp", None)])
        self.assertIn(self.opcao("Confirmar"), self.botoes)
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.encomendas, 1)
        self.assertEqual(self.registados, [], "nada se regista, e muito menos o nome")

    def test_quem_ja_deu_os_dados_nao_e_perguntado_outra_vez(self) -> None:
        self.com.ficha = {"nome": ("dado", NOME), "numero": ("whatsapp", None)}
        self.confirmar()
        self.assertEqual(self.encomendas, 1)

    def test_o_nome_nao_fica_na_conversa_nem_nas_respostas(self) -> None:
        self.com.pede = list(CAMPOS)
        self.confirmar()
        for resposta in (NOME, "999 111 222", NIF, "999 333 444", EMAIL, "tocar à campainha azul"):
            self.escreve(resposta)
        self.assertTrue(self.texto.startswith(T["completos"]), self.texto)
        historia = SEM_ACASO.sub("", asyncio.run(self._historia()))
        enviadas = SEM_ACASO.sub("", repr(self.conversa.saida.enviadas))
        for segredo in ("Zuleica", "999 111", "999111", NIF, "999 333", "999333", EMAIL, "campainha"):
            with self.subTest(segredo=segredo):
                self.assertNotIn(segredo, historia)
                self.assertNotIn(segredo, enviadas)
        self.assertIn(MARCA_DOS_DADOS, historia)

    def test_a_procura_so_larga_o_que_e_do_acaso(self) -> None:
        self.assertNotIn("999111", SEM_ACASO.sub("", "2026-12-25T13:20:38.999111Z"))
        self.assertNotIn("999111", SEM_ACASO.sub("", "9dd1363a-eeae-4f6d-b48f-999111d20edc"))
        for fica in ("999111" + "222", "+244" + "999111" + "222", "numero.999111", NIF):
            self.assertEqual(SEM_ACASO.sub("", fica), fica)

    def test_controlo_sem_o_separar_o_nome_ficava_na_conversa(self) -> None:
        self.confirmar()
        self.ligada = False
        self.escreve(NOME)
        self.assertIn("Zuleica", asyncio.run(self._historia()))

    def test_validacao_pede_outra_vez_com_o_motivo(self) -> None:
        self.com.pede.append("nif")
        self.confirmar()
        for mau in ("12345", "?!", "Nome Que Nao Serve"):
            with self.subTest(nome=mau):
                self.escreve(mau)
                self.assertEqual(self.texto, T["nome_invalido"])
        self.escreve(NOME)
        self.escreve("12")
        self.assertEqual(self.texto, T["numero_invalido"])
        self.toca(BOTAO_ESTE_NUMERO)
        self.assertEqual(self.texto, T["nif"])
        self.escreve("54170")
        self.assertEqual(self.texto, T["nif_invalido"])
        self.assertNotIn("nif", self.com.ficha)
        self.escreve(f"NIF: {NIF}")
        self.assertIn("nif", self.com.ficha)
        self.assertEqual(self.encomendas, 0)

    def test_timeout_nada_se_cria_e_a_pergunta_vence(self) -> None:
        self.confirmar()
        final = self.conversa.grafo.get_state(self.conversa.config).values
        self.assertEqual(final["identificacao"]["passo"], "nome")
        self.assertIsNotNone(final["cart"])
        self.conversa.relogio.agora += PRAZO_DA_PERGUNTA_S + 1
        self.escreve(NOME)
        self.assertEqual((self.com.escritas, self.encomendas), ([], 0))

    def test_transitoria_nao_avanca_e_pede_para_tentar_depois(self) -> None:
        self.com.caidas = {FALTA}
        self.confirmar()
        self.assertTrue(self.texto.startswith(T["indisponiveis"]), self.texto)
        self.com.caidas = set()
        self.nova_conversa(_loja())
        self.confirmar()
        self.com.caidas = {GUARDAR}
        self.escreve(NOME)
        self.assertEqual(self.texto, T["falha"])
        self.assertEqual((self.encomendas, set(self.registados)), (0, {"erro"}))
        self.com.caidas = set()
        self.escreve(NOME)
        self.assertEqual(self.texto, T["numero"])

    def test_permanente_a_recusa_oferece_um_colega_e_nao_encomenda(self) -> None:
        self.com.pede.append("nif")
        self.confirmar()
        final = self.escreve("não quero dar o meu nome")
        self.assertEqual((self.texto, self.botoes), (T["nome_recusa"], self.saidas()))
        self.assertIsNotNone(final["cart"], "o carrinho fica")
        self.escreve(NOME)
        self.toca(BOTAO_OUTRO_NUMERO)
        self.escreve("não quero")
        self.assertEqual(self.texto, T["numero_recusa"])
        self.escreve("999 111 222")
        self.escreve("não tenho")
        self.assertEqual((self.texto, self.botoes), (T["nif_recusa"], self.saidas()))
        self.assertEqual((self.encomendas, self.registados), (0, ["recusa"] * 3))

    def test_parcial_o_nome_fica_quando_a_encomenda_falha(self) -> None:
        self.confirmar()
        self.escreve(NOME)
        self.toca(BOTAO_ESTE_NUMERO)
        self.com.caidas = {CRIAR}
        self.lote(botao=self.opcao("Confirmar"))
        self.assertEqual(self.com.ficha["nome"], ("dado", NOME))
        self.com.caidas = set()
        self.conversa.relogio.agora += 60
        self.confirmar()
        self.assertNotEqual(self.texto, T["nome"])

    def test_concorrente_vale_o_ultimo_nome_com_aviso(self) -> None:
        self.confirmar()
        self.lote("Ana Paula", NOME)
        self.assertEqual(self.com.escritas, [("nome", "dado", NOME)])
        self.assertEqual(self.texto.splitlines(), [T["nome_trocado"], T["numero"]])
        self.escreve("Zuleica Maria Ndembo")
        self.assertEqual(self.com.ficha["nome"], ("dado", "Zuleica Maria Ndembo"))
        self.assertIn(T["nome_trocado"], self.texto)

    def test_os_pedacos_de_um_nome_juntam_se(self) -> None:
        self.confirmar()
        self.lote("Ana", "Maria", "da Costa")
        self.assertEqual(self.com.escritas, [("nome", "dado", "Ana Maria da Costa")])
        self.assertEqual(self.texto, T["numero"])

    def test_o_nome_e_o_numero_no_mesmo_lote(self) -> None:
        self.confirmar()
        self.lote(NOME, "999 111 222")
        self.assertEqual(self.com.ficha, {"nome": ("dado", NOME), "numero": ("dado", "999 111 222")})
        self.assertTrue(self.texto.startswith(T["completos"]), self.texto)

    def test_o_nome_e_uma_duvida_no_mesmo_lote_nao_a_calam(self) -> None:
        self.confirmar()
        self.lote(NOME, "para quê?")
        self.assertEqual(self.com.ficha["nome"], ("dado", NOME))
        self.assertEqual(self.texto, f"{T['outra_mensagem']}\n{T['numero']}")

    def test_uma_duvida_tem_resposta_e_a_saida_do_colega(self) -> None:
        self.com.pede = ["nome", "numero", "nif"]
        self.confirmar()
        self.escreve("para quê?")
        self.assertEqual((self.texto, self.botoes), (T["nome_duvida"], self.saidas()))
        self.escreve(NOME)
        self.escreve("quem vê isto?")
        self.assertEqual(self.texto, f"{T['duvida']}\n{T['numero']}")
        self.toca(BOTAO_ESTE_NUMERO)
        self.escreve("para quê?")
        self.assertEqual((self.texto, self.botoes), (f"{T['duvida']}\n{T['nif']}", self.saidas()))

    def test_o_nome_que_chega_tarde_nao_fica_na_conversa(self) -> None:
        self.confirmar()
        self.conversa.relogio.avancar(3_700)
        self.escreve("Ana Maria Ndembo")
        self.assertEqual(self.com.ficha["nome"], ("dado", "Ana Maria Ndembo"))
        self.assertNotIn("Ndembo", asyncio.run(self._historia()))
        self.assertEqual(self.encomendas, 0)

    def test_o_nif_escrito_depois_de_mudar_de_assunto_nao_fica_na_conversa(self) -> None:
        self.com.pede = ["nif"]
        self.confirmar()
        self.escreve("quero um perfume rosa")
        self.escreve(NIF)
        self.assertEqual(self.com.ficha["nif"], ("dado", NIF))
        self.assertNotIn(NIF, asyncio.run(self._historia()))

    def test_o_turno_repetido_responde_o_mesmo(self) -> None:
        self.confirmar()
        for _ in range(2):
            self.lote(NOME, wamid="wamid.repetido")
            self.assertEqual(self.texto.splitlines()[-1], T["numero"])
        self.assertEqual(self.com.ficha["nome"], ("dado", NOME))


class TestAntesDoResumo(ComDados):
    """KAM-673. O que falta pergunta-se com o carrinho a vista, e o «Confirmar» so sai quando ja encomenda."""

    def titulos(self) -> list[str]:
        return [titulo_do_botao(b) for b in self.botoes]

    def test_um_so_confirmar_para_quem_compra_pela_primeira_vez(self) -> None:
        confirmar = 0
        self.diz("quero comprar uma camisa azul")
        confirmar += "Confirmar" in self.titulos()
        self.assertIn("Camisa Azul", self.texto)
        self.assertIn("Total: 12 500 Kz", self.texto)
        self.assertEqual(self.texto.splitlines()[-1], T["nome"])
        self.assertEqual(self.titulos(), ["Mudar carrinho", "Cancelar"])
        self.escreve(NOME)
        confirmar += "Confirmar" in self.titulos()
        self.toca(BOTAO_ESTE_NUMERO)
        confirmar += "Confirmar" in self.titulos()
        self.toca(self.opcao("Confirmar"))
        self.assertEqual((confirmar, self.encomendas), (1, 1))

    def test_com_o_nome_sabido_falta_so_o_numero(self) -> None:
        self.com.ficha = {"nome": ("dado", NOME)}
        self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.texto.splitlines()[-1], T["numero"])
        self.assertEqual(self.titulos(), ["Usar este número", "Outro número", "Mudar carrinho"])

    def test_sem_se_saber_o_que_falta_o_resumo_sai_e_a_porta_fica(self) -> None:
        self.com.caidas = {FALTA}
        self.diz("quero comprar uma camisa azul")
        self.assertIn("Confirmar", self.titulos())
        self.assertNotIn(T["nome"], self.texto)
        self.com.caidas = set()
        self.toca(self.opcao("Confirmar"))
        self.assertEqual((self.texto, self.encomendas), (T["nome"], 0))

    def test_o_que_se_escreve_sobre_o_carrinho_nao_e_o_nome(self) -> None:
        for dito, espera in (
            ("3", "3 unidades"), ("tira a camisa", "O carrinho está vazio"), ("finalizar", T["nome"]), ("mais uma", "2 unidades"),
        ):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                self.escreve(dito)
                self.assertEqual(self.com.escritas, [])
                self.assertIn(espera, self.texto)
                self.assertNotIn(T["nome_invalido"], self.texto)

    def test_a_cada_resposta_que_nao_serve_as_saidas_ficam(self) -> None:
        self.diz("quero comprar uma camisa azul")
        for dito, texto in (("obrigado", T["nome_falta"]), ("confirmar", T["nome_falta"]), ("12345", T["nome_invalido"])):
            with self.subTest(dito):
                self.escreve(dito)
                self.assertEqual(self.texto, texto)
                self.assertEqual(self.titulos()[:2], ["Mudar carrinho", "Cancelar"])

    def test_com_o_numero_por_dizer_o_carrinho_ainda_se_muda(self) -> None:
        self.com.ficha = {"nome": ("dado", NOME)}
        self.diz("quero comprar uma camisa azul")
        self.escreve("3")
        self.assertIn("3 unidades", self.texto)
        self.assertEqual(self.texto.splitlines()[-1], T["numero"])

    def test_um_artigo_do_carrinho_nao_e_o_nome(self) -> None:
        self.diz("quero comprar um perfume rosa")
        self.escreve("e o perfume")
        self.assertEqual(self.com.escritas, [])
        self.escreve("ver carrinho")
        self.escreve("Rosa")
        self.assertEqual(self.com.escritas, [("nome", "dado", "Rosa")])

    def test_o_turno_repetido_nao_deixa_o_nome_na_conversa(self) -> None:
        self.diz("quero comprar uma camisa azul")
        for _ in range(2):
            self.lote(NOME, "ver carrinho", wamid="wamid.repetido")
        self.assertNotIn("Zuleica", asyncio.run(self._historia()))

    def test_sem_as_varias_linhas_nao_ha_botao_que_ninguem_trata(self) -> None:
        self.nova_conversa(_loja(), varias_linhas=False)
        self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.texto.splitlines()[-1], T["nome"])
        self.assertFalse([b for b in self.botoes if b.startswith("cart:")])

    def test_o_mudar_e_o_cancelar_por_baixo_da_pergunta_funcionam(self) -> None:
        self.diz("quero comprar uma camisa azul")
        mudar = self.opcao("Mudar carrinho")
        self.toca(mudar)
        self.assertNotIn(T["nome"], self.texto)
        self.toca("cancelar")
        final = self.escreve("bom dia")
        self.assertIsNone(final.get("cart"))
        self.assertEqual(self.com.escritas, [])

    def test_um_confirmar_antigo_diz_que_ja_nao_vale_e_pergunta_o_que_falta(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca("confirm:ANTIGO")
        self.assertIn("já não está válida. Este é o carrinho", self.texto)
        self.assertEqual(self.texto.splitlines()[-1], T["nome"])
        self.assertEqual(self.encomendas, 0)


class TestONumero(ComDados):
    def setUp(self) -> None:
        super().setUp()
        self.confirmar()
        self.escreve(NOME)

    def test_outro_numero_por_escrito(self) -> None:
        self.toca(BOTAO_OUTRO_NUMERO)
        self.assertEqual((self.texto, self.botoes), (T["outro_numero"], (BOTAO_ESTE_NUMERO, self.botoes[-1])))
        self.escreve("999 111 222")
        self.assertEqual(self.com.escritas[-1], ("numero", "dado", "999 111 222"))
        self.assertTrue(self.texto.startswith(T["completos"]))

    def test_o_sim_escrito_vale_o_toque(self) -> None:
        self.escreve("sim, pode")
        self.assertEqual(self.com.escritas[-1], ("numero", "whatsapp", None))

    def test_um_toque_antigo_nao_guarda_nada(self) -> None:
        self.toca(BOTAO_ESTE_NUMERO)
        escritas = list(self.com.escritas)
        self.toca(BOTAO_ESTE_NUMERO)
        self.toca(f"{PREFIXO_DE_SALTAR}email")
        self.assertEqual((self.com.escritas, self.encomendas), (escritas, 0))


class TestOsOpcionais(ComDados):
    def setUp(self) -> None:
        super().setUp()
        self.com.pede = ["segundo_contacto", "email", "observacoes"]
        self.confirmar()

    def test_saltam_se_por_toque_e_por_escrito(self) -> None:
        self.assertEqual(self.texto.splitlines()[-1], T["segundo_contacto"])
        self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Saltar", "Mudar carrinho"])
        self.toca(self.botoes[0])
        self.escreve("não tenho")
        self.assertEqual(self.texto, T["observacoes"])
        self.escreve("nada")
        self.assertEqual({r for r, _ in self.com.ficha.values()}, {"saltado"})
        self.assertTrue(self.texto.startswith(T["completos"]))

    def test_o_saltar_de_uma_pergunta_ja_respondida_nao_salta_a_seguinte(self) -> None:
        antigo = self.botoes[0]
        self.escreve("999 333 444")
        self.toca(antigo)
        self.assertNotIn("email", self.com.ficha)

    def test_o_mal_escrito_pede_outra_vez_e_o_saltar_continua(self) -> None:
        self.escreve("12")
        self.assertEqual(self.texto, T["segundo_contacto_invalido"])
        self.escreve("999 333 444")
        self.escreve("zuleica@")
        self.assertEqual(self.texto, T["email_invalido"])
        self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Saltar", "Mudar carrinho"])

    def test_as_observacoes_em_bocados_ficam_todas_e_uma_pergunta_diz_se(self) -> None:
        self.toca(self.botoes[0])
        self.toca(self.botoes[0])
        self.lote("tocar à campainha", "quanto custa a entrega?")
        self.assertEqual(self.com.ficha["observacoes"], ("dado", "tocar à campainha; quanto custa a entrega?"))
        self.assertTrue(self.texto.startswith(T["observacoes_a_rever"]), self.texto)

    def test_cancelar_a_meio_larga_as_observacoes(self) -> None:
        self.toca(self.botoes[0])
        self.toca(self.botoes[0])
        self.escreve("tocar à campainha azul")
        self.assertIn("observacoes", self.com.ficha)
        self.escreve("cancelar")
        self.assertNotIn("observacoes", self.com.ficha)


class TestOutraConversa(ComDados):
    def test_quem_muda_de_assunto_nao_fica_preso(self) -> None:
        for texto in ("quero comprar um perfume rosa", "quero falar com um colega", "cancelar", "ver carrinho"):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                self.confirmar()
                self.escreve(texto)
                self.assertNotIn(self.texto, (T["nome"], T["nome_invalido"], T["nome_recusa"]))
                self.assertEqual(self.com.escritas, [])

    def test_o_que_nao_se_percebe_volta_com_a_pergunta_e_o_nome_ainda_se_le(self) -> None:
        """KAM-673. O nome escrito depois de uma frase que nao se percebeu tambem nao era percebido."""
        self.nova_conversa(_loja())
        self.confirmar()
        for texto in ("Rua 9, portão azul", "Zuleica Ndembo"):
            self.escreve(texto)
        self.assertEqual([v for _, _, v in self.com.escritas], ["Zuleica Ndembo"], self.texto)

    def test_a_outra_mensagem_do_lote_nao_se_perde_calada(self) -> None:
        self.confirmar()
        self.lote(NOME, "a que horas fecham?")
        self.assertIn(T["outra_mensagem"], self.texto)
        self.assertEqual(self.com.ficha["nome"], ("dado", NOME))

    def test_sem_a_porta_a_encomenda_nasce_como_antes(self) -> None:
        self.nova_conversa(_loja(), dados_do_cliente=None)
        self.confirmar()
        self.assertEqual((self.encomendas, self.com.quantas(FALTA)), (1, 0))


class TestApagar(ComDados):
    def setUp(self) -> None:
        super().setUp()
        self.com.ficha = {"nome": ("dado", NOME), "numero": ("whatsapp", None)}

    def test_pergunta_antes_e_regista_o_pedido_com_o_toque(self) -> None:
        self.escreve("apaguem os meus dados")
        # A primeira mensagem de uma conversa leva a apresentacao por cima.
        self.assertTrue(self.texto.endswith(T["apagar"]))
        self.assertEqual(self.botoes, (BOTAO_APAGAR_DADOS, BOTAO_NAO_APAGAR_DADOS))
        self.assertTrue(self.com.ficha)
        self.toca(BOTAO_APAGAR_DADOS)
        self.assertEqual((self.texto, self.pedidos_de_eliminacao, self.com.quantas(APAGAR)), (T["apagados"], 1, 0))
        self.assertTrue(self.com.ficha, "quem apaga e o lote, que ve a retencao legal e a encomenda (KAM-576)")

    def test_por_escrito_sim_e_nao(self) -> None:
        self.escreve("quero eliminar o meu nome")
        self.escreve("não")
        self.assertEqual(self.texto, T["fica"])
        self.assertTrue(self.com.ficha)
        self.escreve("quero eliminar o meu nome")
        self.escreve("sim")
        self.assertEqual((self.texto, self.pedidos_de_eliminacao), (T["apagados"], 1))

    def test_o_turno_repetido_volta_a_dizer_que_apagou(self) -> None:
        self.escreve("apaguem os meus dados")
        self.lote("sim", wamid="wamid.apagar")
        self.assertEqual(self.texto, T["apagados"])
        self.lote("sim", wamid="wamid.apagar")
        self.assertEqual(self.texto, T["apagados"])

    def test_a_outra_mensagem_do_lote_nao_se_perde(self) -> None:
        self.lote("apaguem os meus dados", "a que horas fecham?")
        self.assertTrue(self.texto.endswith(f"{T['outra_mensagem']}\n{T['apagar']}"), self.texto)

    def test_a_base_em_baixo_nao_diz_que_ficou_registado(self) -> None:
        with mock.patch("kamba_agr.dados_do_cliente.com_tenant", side_effect=OSError("base")):
            self.toca(BOTAO_APAGAR_DADOS)
        self.assertTrue(self.texto.endswith(T["por_apagar"]))
        self.assertEqual(self.botoes, (BOTAO_HUMANO,))


class TestACopia(ComDados):
    """KAM-576: a copia dos dados que o cliente pede."""

    COPIA = True

    def test_quem_pede_recebe_o_endereco_e_o_pedido_fica_registado(self) -> None:
        for texto in (
            "quero uma cópia dos meus dados", "Cópia dos meus dados", "que dados têm sobre mim?",
            "quais são os dados que vocês guardam sobre mim", "quero ver os meus dados pessoais",
            "quero ter acesso aos meus dados", "podem mandar cópia de todos os meus dados?", "quero os meus dados",
            "manda-me os meus dados", "enviem-me os meus dados pessoais", "mostra os meus dados",
            "quero uma cópia dos dados que têm sobre mim", "que dados tem a loja sobre mim",
            "que informação têm sobre mim?", "o que sabem sobre mim?", "quero uma cópia da minha informação",
            "quero fazer download dos meus dados", "não quero apagar, quero uma cópia dos meus dados",
        ):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                antes = self.pedidos_de_eliminacao
                self.escreve(texto)
                self.assertTrue(self.texto.endswith(T["copia"]), self.texto)
                self.assertEqual((self.pedidos_de_eliminacao - antes, self.botoes), (1, ()))

    def test_o_que_nao_e_um_pedido_da_copia(self) -> None:
        for texto in (
            "mandem os dados para eu pagar", "quais são os dados bancários?", "quero ver os vestidos",
            "mandei a cópia do comprovativo", "os meus dados estão certos?",
            "posso ver os meus dados de entrega antes de confirmar?", "não quero que a loja tenha acesso aos meus dados",
            "não preciso de uma cópia dos meus dados", "não quero receber os meus dados",
            "já enviei a cópia dos meus dados para o vosso email", "quem tem acesso aos meus dados?",
            "quero ver os meus dados bancários", "os dados que têm de mim estão errados, corrijam",
            "posso enviar os meus dados?", "quero os meus dados corrigidos",
        ):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                self.escreve(texto)
                self.assertNotIn(MARCA_DA_COPIA, self.texto)

    def test_quem_pede_as_duas_sabe_que_a_copia_se_pede_antes(self) -> None:
        for texto in ("quero ver os meus dados e apaguem os meus dados", "quero uma cópia dos meus dados e depois apaguem os meus dados"):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                antes = self.pedidos_de_eliminacao
                self.escreve(texto)
                self.assertTrue(self.texto.endswith(f"{T['copia_antes']}\n{T['apagar']}"), self.texto)
                self.assertEqual(self.pedidos_de_eliminacao, antes)

    def test_o_resto_da_mensagem_nao_se_perde(self) -> None:
        self.escreve("quero comprar duas camisas azuis e quero ver os meus dados")
        self.assertTrue(self.texto.endswith(f"{T['outra_mensagem']}\n{T['copia']}"), self.texto)

    def test_so_a_copia_nao_manda_repetir_mensagem_nenhuma(self) -> None:
        """KAM-638, staging, 2027-01-01: o «quero» do proprio pedido passava por uma compra."""
        for texto in (
            "quero uma cópia dos meus dados",
            "Bom dia, gostava de receber uma cópia dos meus dados, por favor",
            "quero ver os meus dados",
            "quero saber que dados têm sobre mim",
        ):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                self.escreve(texto)
                self.assertTrue(self.texto.endswith(T["copia"]), self.texto)
                self.assertNotIn(T["outra_mensagem"], self.texto)

    def test_o_quero_que_serve_a_copia_e_a_compra_conta(self) -> None:
        for texto in ("quero uma cópia dos meus dados e uma camisa azul", "quero ver os meus dados, e quanto custa a camisa?"):
            with self.subTest(texto=texto):
                self.nova_conversa(_loja())
                self.escreve(texto)
                self.assertIn(T["outra_mensagem"], self.texto)

    def test_a_meio_das_perguntas_nao_e_a_resposta(self) -> None:
        for passo in ("nome", "numero", "outro_numero", "nif", "segundo_contacto", "email", "observacoes"):
            for texto in ("Cópia dos meus dados", "quero uma cópia dos meus dados", "Que dados têm sobre mim?"):
                with self.subTest(passo=passo, texto=texto):
                    self.assertIsNone(ler_resposta(passo, texto))

    def test_sem_a_flag_nao_se_promete(self) -> None:
        self.COPIA = False
        self.nova_conversa(_loja())
        self.escreve("quero uma cópia dos meus dados")
        self.assertNotIn(MARCA_DA_COPIA, self.texto)

    def test_a_base_em_baixo_diz_que_nao_deu(self) -> None:
        with mock.patch("kamba_agr.dados_do_cliente.com_tenant", side_effect=OSError("base")):
            self.escreve("quero uma cópia dos meus dados")
        self.assertTrue(self.texto.endswith(T["por_copiar"]))
        self.assertEqual(self.botoes, (BOTAO_HUMANO,))

    def test_a_marca_e_o_texto_sao_os_do_envio(self) -> None:
        fonte = (Path(__file__).resolve().parents[3] / "packages/core-ts/src/resposta/copia.ts").read_text(encoding="utf-8")
        self.assertIn(f'MARCA_DA_COPIA = "{MARCA_DA_COPIA}"', fonte)
        self.assertIn(T["por_copiar"], fonte)
        self.assertIn(MARCA_DA_COPIA, T["copia"])


class TestAPorta(unittest.TestCase):
    """A porta sozinha: o que ela recusa, e o que nunca diz."""

    def porta(self, resposta: Any) -> DadosDoCliente:
        self.avisos: list[str] = []
        cliente = mock.Mock()
        cliente.chamar.side_effect = resposta if isinstance(resposta, Exception) else None
        cliente.chamar.return_value = resposta
        self.cliente = cliente
        return DadosDoCliente(cliente, abrir_ligacao=lambda: None, aviso=self.avisos.append)

    QUEM = {"tenant_id": test_com.TENANT, "contact_id": test_com.CONTACTO, "turn_id": "t1"}

    def test_o_erro_nao_leva_o_que_o_cliente_escreveu(self) -> None:
        porta = self.porta(RuntimeError(f"corpo: {NIF}"))
        with self.assertRaises(DadosPorTratar) as apanhado:
            porta.guardar(**self.QUEM, campo="nif", resposta="dado", valor=NIF)
        self.assertNotIn(NIF, str(apanhado.exception))
        self.assertTrue(apanhado.exception.__suppress_context__)
        self.assertEqual(self.avisos, ["erro"])

    def test_uma_resposta_ilegivel_nao_e_nada_em_falta(self) -> None:
        for valor in (None, {}, {"falta": None}, {"falta": ["morada"]}):
            with self.subTest(valor=valor), self.assertRaises(DadosPorTratar):
                self.porta(valor).falta(**self.QUEM)

    def test_o_pedido_que_ja_estava_em_curso_nao_e_um_erro(self) -> None:
        porta = self.porta({"apagados": 2})
        with mock.patch("kamba_agr.dados_do_cliente.com_tenant", side_effect=PedidoEmCurso("eliminacao", "eliminacao")):
            porta.apagar(**self.QUEM)
        self.assertEqual(self.avisos, [])

    def test_sem_o_pedido_registado_diz_se_que_falhou(self) -> None:
        porta = self.porta({"apagados": 2})
        with mock.patch("kamba_agr.dados_do_cliente.com_tenant", side_effect=OSError("base")):
            with self.assertRaises(DadosPorTratar):
                porta.apagar(**self.QUEM)
        self.cliente.chamar.assert_not_called()


class TestALeitura(unittest.TestCase):
    """Que resposta e cada frase, por passo."""

    CASOS = (
        ("nome", "Ana", ("dado", "nome", "Ana")),
        ("nome", "bom dia, chamo-me João dos Santos", ("dado", "nome", "João dos Santos")),
        ("nome", "O meu nome é Ana, obrigada", ("dado", "nome", "Ana")),
        # Os achados da revisao. Nomes que se liam como outro assunto, e frases que se liam como nomes.
        *(("nome", n, ("dado", "nome", n)) for n in (
            "Maria da Conceição dos Santos Pereira da Silva", "Domingos Preço", "Osvaldo Remédio",
            "Maria dos Remédios", "zuleica ndembo", "Fernando Pessoa",
        )),
        ("nome", "chamo-me Ana e quero saber o preço", ("dado", "nome", "Ana")),
        ("nome", "sou a Ana", ("dado", "nome", "Ana")),
        ("nome", "para quê?", ("duvida", "nome", None)),
        ("nome", "quem vê isto", ("duvida", "nome", None)),
        ("nome", "mas porquê?", ("duvida", "nome", None)),
        ("nome", "agora não", ("invalido", "nome", None)),
        ("nome", "espera um pouco", ("invalido", "nome", None)),
        ("numero", "Boa ideia", ("invalido", "numero", None)),
        ("numero", "volta atrás", None),
        ("numero", "está bem", ("whatsapp", "numero", None)),
        ("numero", "claro que sim", ("whatsapp", "numero", None)),
        ("numero", "o meu número é 999 111 222", ("dado", "numero", "999 111 222")),
        ("numero", "usa o 999111222", ("dado", "numero", "999111222")),
        ("numero", "222 123 456", ("dado", "numero", "222 123 456")),
        ("numero", NIF, ("invalido", "numero", None)),
        ("nif", f"o meu NIF é {NIF}", ("dado", "nif", NIF)),
        ("nif", "541.703.2198", ("dado", "nif", "5417032198")),
        ("nif", "005 417 032 LA 041", ("dado", "nif", "005417032la041")),
        ("nif", "para quê?", ("duvida", "nif", None)),
        ("nome", "prefiro não dizer", ("recusa", "nome", None)),
        *(("nome", dito, ("falta", "nome", None)) for dito in ("olá", "ok", "obrigado", "confirmar", "sim")),
        ("nome", "quero falar com um colega", None),
        # KAM-587: um comando nao e um dado.
        ("nome", "menu", None),
        *(("nome", dito, None) for dito in ("mostra o catálogo", "catálogo", "ver os produtos")),  # KAM-670
        # KAM-673: com o carrinho a vista, isto e sobre ele.
        *(("nome", dito, None) for dito in (
            "tira a camisa", "alterar", "mudar", "afinal são 3", "3", "mais uma", "finalizar", "levantar",
            "prefiro ir buscar", "entrega", "mudar para entrega", "junta uma saia", "outro ponto", "desconto",
            "TIRA A CAMISA", "Mudar Carrinho", "FINALIZAR COMPRA", "também um perfume rosa", "põe mais uma",
            "confirmar encomenda", "multicaixa", "duas camisas", "tamanho M", "entregam amanhã?", "e a taxa?",
        )),
        *(("nome", n, ("dado", "nome", n)) for n in (
            "Mandume", "Mandela", "nelson mandela", "Kwame", "António Casa Nova", "Branco", "Conceição Mendes",
        )),
        *(("numero", dito, None) for dito in ("tira a camisa", "3", "mais uma", "TIRA A CAMISA", "alterar")),
        ("numero", "12", ("invalido", "numero", None)),
        ("numero", "obrigado", ("falta", "numero", None)),
        *(("nome", dito, None) for dito in ("enganei-me", "me enganei", "foi engano", "Rua 9, portão azul")),
        ("nome", "prefiro uma pessoa", None),
        ("observacoes", "tira a camisa", None),
        ("observacoes", "3", None),
        ("observacoes", "a camisa é para oferta", ("dado", "observacoes", "a camisa é para oferta")),
        ("nome", "voltar", None),
        ("nome", "sair", ("invalido", "nome", None)),
        ("observacoes", "menu", None),
        ("observacoes", "mostra o catálogo", None),  # KAM-670
        ("observacoes", "voltar", None),
        ("observacoes", "pode voltar mais tarde", ("dado", "observacoes", "pode voltar mais tarde")),
        ("numero", "outro", ("outro", "numero", None)),
        ("numero", "+351 912 345 678", ("dado", "numero", "+351 912 345 678")),
        ("numero", "o meu nome é Rui Costa", ("dado", "nome", "Rui Costa")),
        (OUTRO_NUMERO, "usa este mesmo", ("whatsapp", "numero", None)),
        ("nif", "00541703LA041", ("invalido", "nif", None)),
        ("nif", "005417032LA041", ("dado", "nif", "005417032la041")),
        ("email", f"é {EMAIL}.", ("dado", "email", EMAIL)),
        ("email", "não uso", ("saltado", "email", None)),
        ("observacoes", "quero que venha embrulhado", ("dado", "observacoes", "quero que venha embrulhado")),
        ("observacoes", "cancelar", None),
        ("observacoes", "", None),
    )

    def test_cada_frase(self) -> None:
        for passo, texto, espera in self.CASOS:
            with self.subTest(passo=passo, texto=texto):
                lida = ler_resposta(passo, texto)
                self.assertEqual(None if lida is None else (lida.tipo, lida.campo, lida.valor), espera)

    def test_a_guarda_de_saida_deixa_passar_os_textos(self) -> None:
        """«o seu NIF. Escreva-o» saia trocado: a guarda le um identificador a seguir a «NIF»."""
        for nome, texto in T.items():
            with self.subTest(texto=nome):
                self.assertIsNone(re.search(r"\d", texto))
                self.assertEqual(veredicto_de_saida(texto), "ok")
        self.assertEqual(veredicto_de_saida("Preciso do seu NIF. Escreva-o."), "fuga", "o controlo")


if __name__ == "__main__":
    unittest.main()
