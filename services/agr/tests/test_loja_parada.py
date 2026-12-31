"""O que o cliente le de uma loja com o assistente parado por falta da mensalidade (KAM-605).

O oraculo dos textos sao os modulos que os guardam: um aviso novo que convide a escrever e que a regra nao apanhe
cai em `test_nenhum_aviso_convida_a_escrever`.
"""

from __future__ import annotations

import asyncio
import datetime
import re
import unittest
from pathlib import Path
from typing import Any

import test_saida
from test_pela_resposta import AGORA, Base, Cursor, Ligacao
from test_saida import CONTACTO, CONVERSA, TENANT

from kamba_agr import aprovacao_da_loja, pagamento_por_concluir, saida
from kamba_agr.loja_parada import (
    BOTAO_DO_COLEGA,
    BOTOES_QUE_PASSAM,
    SQL_ASSISTENTE_PARADO,
    paragem_ligada,
    sem_convites,
)
from kamba_agr.escolhas import Opcao
from kamba_agr.eventos import guardados, handlers, incertas
from kamba_agr.eventos.notificacao import Notificacao
from kamba_agr.eventos.pela_resposta import NotificacaoPelaResposta
from kamba_agr.tls import correccao, preparacao, saida_da_encomenda

RAIZ = Path(__file__).resolve().parents[3]
#: O que nao pode ficar num texto sem botao que lhe responda. Escrito a mao, e mais largo do que a regra.
CONVITE = re.compile(
    r"toque(?! outra vez)|escreva|escrever|diga-|(?<!sua )escolha|pe[çc]a|pergunt|prefere|podemos|outra vez quando|quando quiser|\?", re.IGNORECASE
)
#: Nao sao ao cliente (as notas ao colega) ou so saem a quem tocou num botao que ainda vale.
FORA = {"NOTA_ABERTURA", "NOTA_DA_REFERENCIA", "NOTA_DAS_SAIDAS", "NOTA_SEM_SAIDAS", "NOTA_POR_LER", "NOTA_DO_PEDIDO"}


def textos() -> dict[str, str]:
    """Todos os textos dos avisos, com o nome de cada um."""
    achados: dict[str, str] = {}
    for modulo in (handlers, guardados, incertas, aprovacao_da_loja, pagamento_por_concluir, correccao, preparacao, saida_da_encomenda):
        for nome, valor in vars(modulo).items():
            if not re.match(r"_?(TEXTO|AVISO_DO_MANUAL|NOTA)", nome) or nome in FORA or "AO_DONO" in nome:
                continue
            for chave, texto in valor.items() if hasattr(valor, "items") else [("", valor)]:
                if isinstance(texto, str):
                    achados[f"{modulo.__name__}.{nome}[{chave}]"] = texto
    return achados


class CursorDaLoja(Cursor):
    def execute(self, sql: str, p: tuple = ()) -> None:
        if sql is SQL_ASSISTENTE_PARADO:
            assert p == (self.tenant,), "tenant fora do contexto"
            self.base.instrucoes.append(sql)
            self.linhas = [] if self.base.parada is None else [(self.base.parada,)]
            return
        super().execute(sql, p)


class LigacaoDaLoja(Ligacao):
    def cursor(self) -> CursorDaLoja:
        return CursorDaLoja(self.base)


def base(parada: bool | None) -> Base:
    b = Base(AGORA + datetime.timedelta(hours=3))
    b.parada = parada
    return b


class TestOsTextos(unittest.TestCase):
    def test_nenhum_aviso_convida_a_escrever(self) -> None:
        todos = textos()
        self.assertGreater(len(todos), 60)
        for nome, texto in todos.items():
            with self.subTest(nome):
                # Nenhum aviso e so um convite: leva sempre o que aconteceu, ou o numero do pedido.
                dito = sem_convites(f"Pedido: K-1042\n{texto}", {})
                self.assertIsNone(CONVITE.search(dito), dito)

    def test_o_que_aconteceu_fica_sempre_dito(self) -> None:
        """A primeira frase de cada aviso, salvo quando ela propria e o convite."""
        so_convites = []
        for nome, texto in textos().items():
            primeira = re.split(r"(?<=[.?!])\s", texto.split("\n")[0])[0]
            if primeira not in sem_convites(f"Pedido: K-1042\n{texto}", {}):
                so_convites.append(primeira)
        for primeira in so_convites:
            with self.subTest(primeira):
                self.assertRegex(primeira, r"(?i)^(\S+ ){0,6}?\S*(toque|escreva|escolha|prefere|quer|diga|pe[çc]a|pode)|\?$|escreva «já paguei»")

    def test_como_se_paga_sai_inteiro(self) -> None:
        for instrucoes in (
            "Transfira para a conta de ensaio e escreva o número do pedido na descrição.",
            "No Multicaixa Express, escolha Transferir.\nQuer confirmar? Toque em Enviar.",
        ):
            texto = f"{instrucoes}\n\n{handlers.TEXTO_DO_VALOR_MANUAL} 45 000 Kz\nPague até amanhã\n\nDepois escreva «já paguei»."
            with self.subTest(instrucoes):
                self.assertEqual(
                    sem_convites(texto, {}),
                    f"{instrucoes}\n\n{handlers.TEXTO_DO_VALOR_MANUAL} 45 000 Kz\nPague até amanhã\n\nDepois fale com um colega da loja.",
                )

    def test_o_que_muda(self) -> None:
        for texto, ficam, dito in (
            (handlers.TEXTO_DO_EXPIRADO, {}, "O prazo para pagar o seu pedido terminou, e os artigos deixaram de estar reservados."),
            (
                handlers.TEXTO_DA_LOJA_QUE_CANCELOU, {},
                "A loja cancelou o seu pedido, e os artigos deixaram de estar reservados. Se já o pagou, fale com um colega da loja.",
            ),
            (pagamento_por_concluir.TEXTO_DE_QUEM_JA_PAGOU, {}, "Se já pagou, fale com um colega da loja."),
            ("Não.\nPrefere falar com um colega da loja?", {}, "Não.\nSe precisar, fale com um colega da loja."),
            # Com o botao la, a frase vale: o toque passa.
            (
                "Se já pagou, não pague outra vez: toque em «Já paguei», e peço de novo.", {"pago:K": "Já paguei"},
                "Se já pagou, não pague outra vez: toque em «Já paguei», e peço de novo.",
            ),
            ("Falta isto:\n- 2 x Toque Suave\n\nComo prefere fazer?", {"falta:seguir_sem_ele:1": "Seguir sem ele"},
             "Falta isto:\n- 2 x Toque Suave\n\nComo prefere fazer?"),
            ("Falta isto:\n- 2 x Quer Mais?\n\nComo prefere fazer?", {}, "Falta isto:\n- 2 x Quer Mais?"),
            ("Tem dois pedidos. Qual deles pagou?", {"pago:K": "K-1042"}, "Tem dois pedidos. Qual deles pagou?"),
            (preparacao.TEXTOS_DA_PREPARACAO["por_registar"], {BOTAO_DO_COLEGA: "Falar com um colega"}, preparacao.TEXTOS_DA_PREPARACAO["por_registar"]),
            ("Pague até 30/12/2026 às 18h00.\nValor: 12.500,00 Kz", {}, "Pague até 30/12/2026 às 18h00.\nValor: 12.500,00 Kz"),
        ):
            with self.subTest(texto):
                self.assertEqual(sem_convites(texto, ficam), dito)


class TestAsDuasPortas(unittest.TestCase):
    def avisar(self, b: Base, *, paragem: bool = True, **campos: Any) -> dict[str, Any]:
        NotificacaoPelaResposta(lambda: LigacaoDaLoja(b), relogio=lambda: AGORA, paragem=paragem).notificar(
            tenant_id=TENANT, chave="k",
            notificacao=Notificacao(contact_id=CONTACTO, conversation_id=CONVERSA, template="order_expired", **campos),
        )
        return b.respostas[0]

    def responder(self, b: Base, estado: dict[str, Any], **campos: Any) -> dict[str, Any]:
        porta = saida.SaidaPorEvento(lambda: LigacaoDaLoja(b), paragem=True)
        asyncio.run(porta.enfileirar(estado, chave="k", **campos))
        return b.respostas[0]

    def test_o_aviso_de_uma_loja_parada_perde_o_convite_e_o_botao(self) -> None:
        campos = {"texto": handlers.TEXTO_DO_EXPIRADO, "botoes": ("refazer:K-1042",)}
        dita = self.avisar(base(True), **campos)
        self.assertNotIn("Refazer", dita["texto"] + str(dita["botoes"]))
        # Quem se manda falar com um colega leva o botao: escrito, o pedido nao chegava a ninguem.
        dita = self.avisar(base(True), **{**campos, "texto": handlers.TEXTO_DA_LOJA_QUE_CANCELOU})
        self.assertIn(BOTAO_DO_COLEGA, str(dita["botoes"]))
        self.assertNotIn("refazer:", str(dita["botoes"]))
        for b, paragem in ((base(False), True), (base(None), True), (base(True), False)):
            dita = self.avisar(b, paragem=paragem, **campos)
            self.assertEqual(dita["texto"], handlers.TEXTO_DO_EXPIRADO)
            self.assertIn("refazer:K-1042", str(dita["botoes"]))
        self.assertNotIn(SQL_ASSISTENTE_PARADO, b.instrucoes)

    def test_as_opcoes_que_respondem_a_loja_ficam(self) -> None:
        dita = self.avisar(
            base(True), texto="Aceita a mudança?", efeito=True,
            opcoes=(Opcao("corr:aceitar:1", "Aceitar mudança"), Opcao("menu:ver", "Ver o menu"), Opcao(BOTAO_DO_COLEGA, "Falar com um colega")),
        )
        self.assertEqual(dita["texto"], "Aceita a mudança?")
        ids = str(dita["botoes"]) + str(dita["lista"])
        self.assertIn("corr:aceitar:1", ids)
        self.assertIn(BOTAO_DO_COLEGA, ids)
        self.assertNotIn("menu:ver", ids)

    def test_a_resposta_a_um_toque_tambem_e_a_do_dono_nao(self) -> None:
        campos = {"texto": "O pedido expirou. Se quiser, escreva o nome de outro produto."}
        campos["botoes"] = ("pagar:K-1042", "menu:ver")
        dita = self.responder(base(True), test_saida.estado(), **campos)
        self.assertEqual(dita["texto"], "O pedido expirou.")
        self.assertNotIn("menu:ver", str(dita["botoes"]))
        do_dono = self.responder(base(True), {**test_saida.estado(), "persona": "dono"}, **campos)
        self.assertEqual(do_dono["texto"], campos["texto"])


class TestAsDuasListas(unittest.TestCase):
    def test_os_botoes_que_ficam_sao_os_que_o_chr_deixa_passar(self) -> None:
        fonte = (RAIZ / "packages/core-ts/src/chr/chr.ts").read_text(encoding="utf-8")
        bloco = re.search(r"const BOTOES_COM_O_ASSISTENTE_PARADO = \[(.*?)\]", fonte, re.DOTALL)
        assert bloco is not None
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', bloco[1])), BOTOES_QUE_PASSAM)
        self.assertIn(BOTAO_DO_COLEGA, saida.TITULOS)

    def test_os_toques_das_mensagens_da_meta_passam_todos(self) -> None:
        fonte = (RAIZ / "packages/core-ts/src/modelos_da_meta/catalogo.ts").read_text(encoding="utf-8")
        toques = re.findall(r"payload: \([^)]*\) => [`\"]([a-z_]+:?)", fonte)
        self.assertEqual(len(toques), 3)
        self.assertLessEqual(set(toques), {*BOTOES_QUE_PASSAM, BOTAO_DO_COLEGA})

    def test_so_as_duas_flags_a_ligam(self) -> None:
        duas = {"KAMBA_MENSALIDADE": "ligada", "KAMBA_PARAGEM_DO_ASSISTENTE": " ligada "}
        self.assertTrue(paragem_ligada(duas))
        for em_falta in duas:
            self.assertFalse(paragem_ligada({**duas, em_falta: "true"}))


if __name__ == "__main__":
    unittest.main()
