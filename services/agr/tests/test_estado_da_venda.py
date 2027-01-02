"""KAM-416: o passo da venda que cada turno deixa, um ensaio por estado do documento que ja existe.

As conversas correm no grafo inteiro, sobre os duplos dos outros ensaios do Vendedor; o que se
confere e o `passo_do_turno` sobre o estado com que o grafo acabou. O que a base guarda e o que a
`platform.estado_da_venda` responde medem-se em `db/tests_agr/test_passo_da_venda.py`.
"""

from __future__ import annotations

import asyncio
import functools
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from apoio import TrancaFalsa, invocacao_crua
from kamba_agr.admissao import Admissao, Tectos
from kamba_agr.contexto import ler_invocacao
from kamba_agr.tls import estado_da_venda as guarda
from kamba_agr.tls.estado_da_venda import PassoDaVenda
from kamba_agr.saida import INICIO_DO_TURNO
from kamba_agr.turno import ExecutorDeTurnos, Palavra
from kamba_agr.verticais.vendedor import estado_da_venda as ev
from test_carrinho_de_varias_linhas import CAMISA, ComVariasLinhas, _loja
from test_consulta_da_encomenda import Conversa as ConversaDaConsulta
from test_consulta_da_encomenda import aberta
from test_dados_do_cliente import NOME, ComDados
from test_entrega_ao_domicilio import MAIANGA, MORADA, RECEBER, VIANA, ComEntrega
from test_ficha_do_produto import COMPRAR, DETALHES, FICHA, SEM_STOCK, Fichas
from test_ficha_do_produto import conversa as conversa_da_ficha
from test_ponto_de_levantamento import TALATONA
from test_revisao_da_encomenda import ComRevisao

AGORA = 1_000.0


class _Passos:
    """O passo de um turno, lido como o `turno.py` o le."""

    def passo(self, fim: dict[str, Any]) -> PassoDaVenda | None:
        return ev.passo_do_turno(fim, self.conversa.relogio())  # type: ignore[attr-defined]

    def detalhe(self, fim: dict[str, Any]) -> str | None:
        """KAM-663: o que se perguntou dentro do passo."""
        return ev.passo_com_o_detalhe(fim, self.conversa.relogio()).detalhe  # type: ignore[attr-defined,union-attr]

    def assertPasso(self, fim: dict[str, Any], estado: str) -> None:  # noqa: N802
        passo = self.passo(fim)
        self.assertIsNotNone(passo)  # type: ignore[attr-defined]
        self.assertEqual((passo.estado, passo.so_a_partir_de), (estado, None))  # type: ignore[attr-defined]

    def assertFica(self, fim: dict[str, Any]) -> None:  # noqa: N802
        """So escreve numa conversa que ainda nao tem passo nenhum."""
        passo = self.passo(fim)
        self.assertEqual(passo.so_a_partir_de, (None, ev.ATENDIMENTO_INICIAL))  # type: ignore[attr-defined]


    def assertComecaSemEncomenda(self, fim: dict[str, Any], estado: str) -> None:  # noqa: N802
        """Escreve de qualquer passo antes da encomenda, e nunca por cima de uma."""
        passo = self.passo(fim)
        self.assertEqual(passo.estado, estado)  # type: ignore[attr-defined]
        for antes in (None, ev.VENDA_CONCLUIDA, ev.REVISAO_DA_ENCOMENDA):
            self.assertIn(antes, passo.so_a_partir_de)  # type: ignore[attr-defined]
        for depois in (ev.CONFIRMACAO_DA_ENCOMENDA, ev.PAGAMENTO_PENDENTE, "pagamento_confirmado"):
            self.assertNotIn(depois, passo.so_a_partir_de)  # type: ignore[attr-defined]


class TestUmTurnoPorEstado(_Passos, ComRevisao):
    def test_s01_uma_saudacao(self) -> None:
        passo = self.passo(self.diz("olá, bom dia"))
        self.assertEqual(passo.estado, ev.ATENDIMENTO_INICIAL)
        self.assertNotIn(ev.CARRINHO, passo.so_a_partir_de)
        self.assertNotIn(ev.PAGAMENTO_PENDENTE, passo.so_a_partir_de)

    def test_s02_uma_mensagem_que_ainda_nao_diz_o_que_quer(self) -> None:
        for texto in ("xpto asdf", "onde fica a loja?"):
            with self.subTest(texto):
                fim = self.diz(texto)
                self.assertEqual(self.passo(fim).estado, ev.IDENTIFICACAO_DA_INTENCAO)
                self.assertFica(fim)

    def test_s03_uma_pesquisa_sem_resultados(self) -> None:
        self.assertComecaSemEncomenda(self.diz("têm bicicletas?"), ev.PESQUISA_DE_PRODUTOS)

    def test_s04_uma_pesquisa_com_resultados(self) -> None:
        self.assertPasso(self.diz("quanto custa a camisa azul?"), ev.APRESENTACAO_DE_RESULTADOS)

    def test_s05_o_toque_num_artigo(self) -> None:
        self.assertPasso(self.toca(f"opt:{CAMISA}"), ev.SELECCAO_DE_PRODUTO)

    def test_s06_a_quantidade_por_dizer(self) -> None:
        self.assertPasso(self.diz("quero comprar 2 ou 3 camisa azul"), ev.CONFIGURACAO_DE_PRODUTO)

    def test_s07_o_carrinho_a_ser_mudado(self) -> None:
        self.compra()
        self.assertPasso(self.toca(self.opcao("Alterar")), ev.CARRINHO)

    def test_s09_o_ponto_por_escolher_e_a_muda_lo(self) -> None:
        fim = self.diz("quero comprar uma camisa azul")
        self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)
        self.assertEqual(self.detalhe(fim), "ponto_de_levantamento")
        self.toca(f"ponto:{TALATONA['id']}")
        self.toca(self.opcao("Alterar"))
        self.assertPasso(self.toca(self.opcao("Ponto de levantamento")), ev.ESCOLHA_DA_ENTREGA)

    def test_s10_o_resumo_final(self) -> None:
        self.assertPasso(self.compra(), ev.REVISAO_DA_ENCOMENDA)

    def test_s11_a_encomenda_registada_leva_a_referencia_dela(self) -> None:
        self.compra()
        fim = self.toca(self.opcao("Confirmar"))
        self.assertPasso(fim, ev.CONFIRMACAO_DA_ENCOMENDA)
        self.assertEqual(self.passo(fim).encomenda, fim["draft"]["dados"]["order_id"])

    def test_s12_e_s13_o_meio_de_pagamento_e_a_troca_dele(self) -> None:
        self.com.meios = ["transferencia", "numerario_loja"]
        self.compra()
        self.assertPasso(self.toca(self.opcao("Confirmar")), ev.SELECCAO_DO_PAGAMENTO)
        um, outro = (i for i in (*self.botoes, *self.lista) if i.startswith("meio:"))
        criada = self.passo(self.toca(um)).encomenda
        fim = self.toca(outro)
        self.assertPasso(fim, ev.PAGAMENTO_PENDENTE)
        self.assertEqual(self.passo(fim).encomenda, criada)

    def test_s20_largar_o_carrinho(self) -> None:
        self.compra()
        fim = self.diz("cancelar")
        self.assertPasso(fim, ev.CANCELAMENTO)
        self.assertIsNone(self.passo(fim).encomenda)

    def test_largar_o_carrinho_com_uma_encomenda_por_pagar_volta_a_ela(self) -> None:
        self.compra()
        self.toca(self.opcao("Confirmar"))
        self.compra()
        fim = self.diz("cancelar")
        self.assertPasso(fim, ev.CANCELAMENTO)
        self.assertEqual((self.passo(fim).encomenda,), fim["cancelamento_pedido"]["pedidos"])

    def test_cancelar_e_comprar_na_mesma_mensagem_e_a_compra(self) -> None:
        self.compra()
        self.lote("cancela", "quero 2 perfume rosa")
        fim = asyncio.run(self.conversa.grafo.aget_state(self.conversa.config)).values
        self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)


class TestOQueNaoMove(_Passos, ComRevisao):
    def test_perguntar_pela_loja_ou_saudar_com_o_carrinho_aberto_nao_o_perde(self) -> None:
        self.compra()
        self.assertFica(self.diz("onde fica a loja?"))
        self.assertFica(self.diz("olá"))

    def test_depois_da_encomenda_so_um_artigo_comeca_outra_venda(self) -> None:
        self.compra()
        self.toca(self.opcao("Confirmar"))
        for texto in ("quero pagar", "tem garantia?", "quero a fatura", "quero comprar"):
            with self.subTest(texto):
                self.assertNotIn(ev.PAGAMENTO_PENDENTE, self.passo(self.diz(texto)).so_a_partir_de)
        self.assertPasso(self.diz("quanto custa a camisa azul?"), ev.APRESENTACAO_DE_RESULTADOS)

    def test_um_botao_de_pagar_antigo_nao_esconde_o_carrinho(self) -> None:
        self.compra()
        for botao in ("pagar:K7Q2M9XA", "forma:numerario_loja:K7Q2M9XA"):
            with self.subTest(botao):
                self.assertIsNone(self.passo(self.toca(botao)))

    def test_um_toque_depois_de_um_ola_nao_e_uma_saudacao(self) -> None:
        self.diz("olá")
        self.assertFica(self.toca("cart:mais:velho"))

    def test_um_cancelar_de_outro_turno_ja_nao_decide(self) -> None:
        self.compra()
        fim = self.diz("cancelar")
        self.assertNotEqual(self.passo({**fim, "turn_id": "outro"}).estado, ev.CANCELAMENTO)

    def test_a_encomenda_incerta_e_o_prazo_tiram_o_carrinho_da_conta(self) -> None:
        fim = self.compra()
        self.assertPasso(fim, ev.REVISAO_DA_ENCOMENDA)
        for troca in ({"criacao_incerta": True}, {"draft_gasto": True}, {"expira_at": 0}):
            with self.subTest(troca):
                self.assertNotEqual(
                    self.passo({**fim, "cart": {**fim["cart"], **troca}}).estado, ev.REVISAO_DA_ENCOMENDA
                )

    def test_a_encomenda_criada_guarda_se_mesmo_que_o_turno_acabe_num_colega(self) -> None:
        self.compra()
        fim = self.toca(self.opcao("Confirmar"))
        self.assertPasso({**fim, "handoff": {"handoff_id": "h"}}, ev.CONFIRMACAO_DA_ENCOMENDA)

    def test_um_turno_repetido_uma_passagem_e_o_dono_nao_escrevem(self) -> None:
        fim = self.compra()
        self.assertIsNotNone(self.passo(fim))
        for troca in (
            {"admissao": "turno_repetido"},
            {"handoff": {"handoff_id": "h"}},
            {"persona": "dono"},
            {"vertical": "servicos"},
        ):
            with self.subTest(troca):
                self.assertIsNone(self.passo({**fim, **troca}))
        self.assertIsNone(ev.passo_do_turno(None, AGORA))


class TestCarrinhoVencido(_Passos, ComVariasLinhas):
    def test_o_carrinho_que_expirou_nao_volta_ao_inicio(self) -> None:
        self.diz("quero comprar uma camisa azul")
        mudar = self.opcao("Tirar um artigo")
        self.conversa.relogio.agora += 86_400
        fim = self.toca(mudar)
        self.assertIn("CARRINHO_VENCIDO", fim["avisos"])
        self.assertFica(fim)

    def test_tirar_o_ultimo_artigo_volta_a_perguntar_o_que_procura(self) -> None:
        self.diz("quero comprar uma camisa azul")
        fim = self.toca(self.opcao("Tirar um artigo"))
        self.assertIn("CARRINHO_VAZIO", fim["avisos"])
        passo = self.passo(fim)
        self.assertEqual(passo.estado, ev.IDENTIFICACAO_DA_INTENCAO)
        self.assertIn(ev.ESCOLHA_DA_ENTREGA, passo.so_a_partir_de)
        self.assertNotIn(ev.PAGAMENTO_PENDENTE, passo.so_a_partir_de)


class TestS08(_Passos, ComDados):
    def test_o_nome_por_dizer(self) -> None:
        self.diz("quero comprar uma camisa azul")
        for fim, detalhe in ((self.toca(self.opcao("Confirmar")), "nome"), (self.escreve(NOME), "contacto")):
            self.assertPasso(fim, ev.IDENTIFICACAO_DO_CLIENTE)
            self.assertEqual(self.detalhe(fim), detalhe)


class TestS09AoDomicilio(_Passos, ComEntrega):
    """KAM-395: enquanto falta uma pergunta da entrega, a venda esta na escolha dela."""

    def test_s09_da_modalidade_a_morada(self) -> None:
        for turno, detalhe in (
            (self.comprar, "modalidade"),
            (lambda: self.toca(RECEBER), "zona"),
            (lambda: self.toca(f"zona:{MAIANGA['id']}"), "bairro"),
            (lambda: self.toca(next(iter(self.lista))), "morada"),
        ):
            fim = turno()
            self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)
            self.assertEqual(self.detalhe(fim), detalhe)
        self.assertPasso(self.diz(MORADA), ev.REVISAO_DA_ENCOMENDA)
        self.assertPasso(self.toca("modo:mudar"), ev.ESCOLHA_DA_ENTREGA)

    def test_s09_os_avisos_da_entrega(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        for dito, aviso in (
            ("Benguela", "FORA_DAS_ZONAS"),
            ("Maianga ou Viana Sede", "ZONA_POR_ESCOLHER"),
            ("rua da farmácia, portão azul", "MORADA_ANTES_DA_ZONA"),
        ):
            with self.subTest(aviso):
                fim = self.diz(dito)
                self.assertIn(aviso, fim["avisos"])
                self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)

    def test_s09_a_duvida_entre_duas_zonas_nao_e_entre_artigos(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        fim = self.diz("o quinto")
        self.assertIn("QUAL_DAS_OPCOES", fim["avisos"])
        self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)

    def test_s09_a_zona_desligada_depois_do_resumo(self) -> None:
        self.ate_a_referencia()
        self.assertPasso(self.diz(MORADA), ev.REVISAO_DA_ENCOMENDA)
        self.com.zonas = [dict(MAIANGA)]
        fim = self.toca(self.confirmar())
        self.assertIn("ZONA_INDISPONIVEL", fim["avisos"])
        self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)

    def test_s09_uma_mudanca_que_falha_deixa_a_pergunta(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 3
        fim = self.diz("é para Viana Sede")
        self.assertIn("CARRINHO_POR_ACTUALIZAR", fim["avisos"])
        self.assertPasso(fim, ev.ESCOLHA_DA_ENTREGA)

    def test_o_que_nao_e_da_entrega(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.assertFica(self.diz("a que horas fecham?"))
        self.assertPasso(self.diz("quanto custa o perfume rosa?"), ev.APRESENTACAO_DE_RESULTADOS)

    def test_um_aviso_com_a_escolha_completa_e_o_resumo(self) -> None:
        self.ate_a_referencia()
        fim = self.diz("Rua 5, casa azul, e quero mais um perfume rosa")
        self.assertIn("ENTREGA_OUTRA_MENSAGEM", fim["avisos"])
        self.assertPasso(fim, ev.REVISAO_DA_ENCOMENDA)

    def test_com_a_entrega_desligada_no_com_nao_ha_o_que_escolher(self) -> None:
        self.com.desligado = True
        self.assertPasso(self.comprar(), ev.REVISAO_DA_ENCOMENDA)


class TestComAFicha(unittest.TestCase):
    """KAM-388: os botoes do artigo escolhido."""

    def test_s05_e_s06_ver_detalhes_e_comprar(self) -> None:
        for toque, estado in (
            (COMPRAR, ev.CONFIGURACAO_DE_PRODUTO),
            (DETALHES, ev.SELECCAO_DE_PRODUTO),
            (f"art:comprar:{SEM_STOCK.sku}", ev.SELECCAO_DE_PRODUTO),
        ):
            with self.subTest(toque):
                c = conversa_da_ficha(Fichas(*FICHA))
                c.turno("quanto custa a camisa polo?")
                self.assertEqual(ev.passo_do_turno(c.toca(toque), 0), PassoDaVenda(estado))


class TestDepoisDaEncomenda(unittest.TestCase):
    def test_s13_ver_como_pagar(self) -> None:
        conversa = ConversaDaConsulta(aberta("K7Q2M9XA"))
        passo = ev.passo_do_turno(conversa.toca("pagar:K7Q2M9XA"), AGORA)
        self.assertEqual(passo, PassoDaVenda(ev.PAGAMENTO_PENDENTE, encomenda="K7Q2M9XA"))

    def test_s14_o_cliente_disse_que_pagou(self) -> None:
        fim = {
            "vertical": "vendedor",
            "persona": "cliente",
            "intent": "pagamento_estado",
            "avisos": ("PAGAMENTO_DECLARADO",),
        }
        self.assertEqual(
            ev.passo_do_turno(fim, AGORA), PassoDaVenda(ev.PAGAMENTO_EM_VERIFICACAO, declarada=True)
        )
        # Com dois por pagar, e o da lista que se declara, e nao o ultimo.
        tocado = {**fim, "input_kind": "interactive", "botao": "pago:K7Q2M9XA"}
        self.assertEqual(
            ev.passo_do_turno(tocado, AGORA), PassoDaVenda(ev.PAGAMENTO_EM_VERIFICACAO, encomenda="K7Q2M9XA")
        )

    def test_s13_mudar_a_forma_de_pagar(self) -> None:
        fim = {"vertical": "vendedor", "persona": "cliente", "input_kind": "interactive",
               "botao": "forma:numerario_loja:K7Q2M9XA"}
        self.assertEqual(
            ev.passo_do_turno(fim, AGORA), PassoDaVenda(ev.PAGAMENTO_PENDENTE, encomenda="K7Q2M9XA")
        )


class TestAGuarda(unittest.TestCase):
    INVOCACAO = SimpleNamespace(tenant_id="t", conversation_id="c")

    def _acabar(self, **portas: Any) -> list[str]:
        avisos: list[str] = []
        porta = guarda.GuardaDoEstadoDaVenda(
            **{
                "abrir_ligacao": mock.Mock(),
                "passo_do_turno": lambda _fim, _agora: PassoDaVenda(ev.CARRINHO),
                **portas,
            },
            aviso=avisos.append,
        )
        asyncio.run(porta.ao_acabar(self.INVOCACAO, {}))  # type: ignore[arg-type]
        return avisos

    def test_a_base_em_baixo_ou_um_erro_nosso_nao_falham_o_turno(self) -> None:
        self.assertEqual(self._acabar(abrir_ligacao=mock.Mock(side_effect=OSError)), ["oserror"])
        self.assertEqual(self._acabar(passo_do_turno=mock.Mock(side_effect=KeyError)), ["keyerror"])

    def test_sem_passo_nao_se_abre_ligacao(self) -> None:
        abrir = mock.Mock()
        self.assertEqual(self._acabar(abrir_ligacao=abrir, passo_do_turno=lambda *_: None), [])
        abrir.assert_not_called()

    def test_uma_ligacao_lenta_ja_nao_escreve(self) -> None:
        """O fio que perdeu o prazo nao para, e escrevia por cima do turno seguinte."""
        ligacao = mock.Mock()
        with mock.patch.object(guarda, "PRAZO_DA_LIGACAO_S", -1.0):
            self.assertEqual(self._acabar(abrir_ligacao=lambda: ligacao), ["timeouterror"])
        ligacao.cursor.assert_not_called()
        ligacao.close.assert_called_once_with()

    def _voltar(self, antes: str | None, *, voltou: bool = True, prazo: float = 1.0) -> tuple[list[Any], list[str], int]:
        """Um turno de quem esta em `antes`. Devolve o que se registou, os avisos e quantas vezes se escreveu."""
        ligacao, registado = mock.Mock(), []
        with (
            mock.patch.object(guarda, "ler", return_value=antes),
            mock.patch.object(guarda, "guardar") as guardar,
            mock.patch.object(guarda, "PRAZO_DA_LIGACAO_S", prazo),
        ):
            avisos = self._acabar(
                abrir_ligacao=lambda: ligacao, voltou=lambda _fim: voltou,
                retomou=lambda tenant, estado: (registado.append((tenant, estado)), time.sleep(2 * prazo if prazo < 1 else 0)),
            )
        ligacao.close.assert_called_once_with()
        return registado, avisos, guardar.call_count

    def test_quem_volta_a_saudar_regista_onde_estava_seja_qual_for_o_estado(self) -> None:
        """KAM-445: a retoma le o estado, e um que este codigo nao conhece regista-se como os outros."""
        for antes, dito in (
            ("preparacao_da_encomenda", "preparacao_da_encomenda"),
            ("um_estado_por_inventar", "um_estado_por_inventar"),
            (None, "nenhum"),
        ):
            with self.subTest(antes):
                self.assertEqual(self._voltar(antes), ([("t", dito)], [], 1))
        self.assertEqual(self._voltar("carrinho", voltou=False), ([], [], 1))

    def test_uma_leitura_que_gastou_o_prazo_ja_nao_deixa_escrever(self) -> None:
        self.assertEqual(self._voltar("carrinho", prazo=0.05), ([("t", "carrinho")], ["timeouterror"], 0))

    def test_uma_base_lenta_larga_o_turno_no_prazo(self) -> None:
        import threading

        solta = threading.Event()
        self.addCleanup(solta.set)
        with mock.patch.object(guarda, "PRAZO_S", 0.05):
            # A espera do fio acaba com o ciclo: um segundo chega para provar a ordem.
            self.assertEqual(self._acabar(abrir_ligacao=lambda: solta.wait(1)), ["timeouterror"])


class TestNoExecutor(unittest.IsolatedAsyncioTestCase):
    """O `turno.py` entrega o estado com que o grafo acabou, e so quando houve grafo."""

    async def _correr(self, *, humano: bool = False, ao_acabar: Any = None) -> tuple[Any, TrancaFalsa]:
        async def palavra(_invocacao: Any) -> Palavra:
            return Palavra(modo="humano" if humano else "bot", handoff_a_espera=False)

        async def reencaminhar(_invocacoes: Any) -> None:
            return None

        class Grafo:
            async def ainvoke(self, _estado: Any, _config: Any) -> dict[str, Any]:
                return {"stage": "fim"}

        async def grafos(_invocacao: Any) -> Any:
            return Grafo()

        trancas = TrancaFalsa()
        executor = ExecutorDeTurnos(
            trancas=trancas, ler_palavra=palavra, grafos=grafos, reencaminhar=reencaminhar,
            admissao=Admissao(tectos=Tectos(coalescencia_ms=0)),
            ao_acabar=ao_acabar and functools.partial(ao_acabar, trancas),
        )
        self.crua = invocacao_crua()
        return await executor.correr(ler_invocacao(self.crua)), trancas

    async def test_recebe_o_estado_final_com_a_tranca_tomada(self) -> None:
        vistos: list[Any] = []

        async def acabou(trancas: TrancaFalsa, invocacao: Any, fim: Any) -> None:
            vistos.append((invocacao.conversation_id, fim, trancas.dentro))

        feito, _ = await self._correr(ao_acabar=acabou)
        self.assertEqual(feito.desfecho, "executado")
        self.assertEqual(vistos, [(self.crua["conversation_id"], {"stage": "fim"}, 1)])

    async def test_com_um_humano_na_conversa_nao_ha_passo_para_guardar(self) -> None:
        ao_acabar = mock.AsyncMock()
        feito, _ = await self._correr(humano=True, ao_acabar=ao_acabar)
        self.assertEqual(feito.desfecho, "entregue_ao_hnd")
        ao_acabar.assert_not_called()

    async def test_com_a_flag_desligada_o_turno_corre_como_antes(self) -> None:
        feito, _ = await self._correr()
        self.assertEqual(feito.desfecho, "executado")


class TestOsNomes(unittest.TestCase):
    def test_os_passos_sao_os_do_check_da_base(self) -> None:
        from pathlib import Path

        [revisao] = (Path(__file__).resolve().parents[3] / "db/migrations/versions").glob(
            "*_estado_da_venda.py"
        )
        texto = revisao.read_text(encoding="utf-8")
        passos = texto[texto.index("PASSOS = (") : texto.index("def upgrade")]
        nossos = {
            v for n, v in vars(ev).items() if n.isupper() and isinstance(v, str) and not n.startswith("_")
            and not n.startswith("PREFIXO") and v.islower()
        } - {ev.VENDA_CONCLUIDA}
        self.assertEqual({p.strip(" \"',") for p in passos.splitlines()[1:] if "'" in p}, nossos)


if __name__ == "__main__":
    unittest.main()
