"""As jornadas do cliente pela pilha inteira (KAM-346, E2; gate G1, so aviso).

Cada jornada e um contacto novo a falar com a loja de dev, pelos servicos reais
(`pilha.py`), e afirma as invariantes da E1 (`invariantes.py`) sobre o que lhe chega.
Uma jornada que falha hoje por um defeito do produto leva `@defeito("<nome>")`, com o
sitio do defeito no comentario: a correccao tira a marca no mesmo PR.

As jornadas correm pela ordem do nome; a que avaria o AGR repoe-no antes de sair.
"""

from __future__ import annotations

import time
import unittest

from tests_jornadas.invariantes import ERRO_DO_ARNES, Cliente, InvarianteViolada, defeito, esperar
from tests_jornadas.pilha import TEXTO_DO_AVISO, parar_a_pilha, pilha

import semente_dev as semente

#: Os dois destinatarios que o Graph falso recusa sempre (`tools/meta-sim/src/graph.ts`).
RECUSADO_131030 = "999100000131"
RECUSADO_10 = "999100000010"

PEDIDO_DE_HUMANO = "quero falar com uma pessoa"

#: A frase da confirmacao do PARAR que promete o que nao acontece (`parar.ts`,
#: `TEXTO_DA_CONFIRMACAO_DO_PARAR`): a correccao aprovada tira-a.
FRASE_FALSA_DO_PARAR = "respondemos como antes"


def setUpModule() -> None:  # noqa: N802
    pilha()


def tearDownModule() -> None:  # noqa: N802
    parar_a_pilha()


class Jornadas(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self.pilha = pilha()
        self.pilha.chatwoot.fora = False

    def tearDown(self) -> None:
        erro = getattr(self, ERRO_DO_ARNES, None)
        if erro is not None:
            raise AssertionError(f"erro do arnes numa jornada marcada: {erro!r}{self._diagnostico()}") from erro

    def _diagnostico(self) -> str:
        return self.pilha.diagnostico()

    def _passagens(self, cliente: Cliente) -> list[tuple]:
        return self.pilha.ler(
            "SELECT h.handoff_id, h.status FROM platform.handoffs h "
            "JOIN platform.conversations c ON c.id = h.conversation_id "
            "WHERE c.contact_id = %s ORDER BY h.opened_at",
            cliente.contacto_id(),
        )

    def _pedir_humano(self, cliente: Cliente) -> str:
        """Pede uma pessoa, exige a I1 e devolve a passagem aberta."""
        antes = len(self._passagens(cliente))
        cliente.dizer(PEDIDO_DE_HUMANO)
        if not esperar(lambda: len(self._passagens(cliente)) > antes):
            raise InvarianteViolada("o pedido de uma pessoa nao abriu passagem")
        return str(self._passagens(cliente)[-1][0])

    # ------------------------------------------------------------ as jornadas

    # KAM-343: o «Continuar» do primeiro contacto regista o consentimento e a pergunta
    # que trouxe o aviso nunca chega ao AGR (`chr.ts`, o gate do passo 5c devolve o
    # aviso e o evento nao e reentregue). Correccao aprovada a 2026-12-14.
    @defeito("pergunta do primeiro contacto perdida")
    def test_01_primeiro_contacto_com_pergunta_e_continuar(self) -> None:
        """A pergunta do primeiro contacto e respondida depois do «Continuar»."""
        cliente = Cliente(self.pilha)
        pergunta = "Bom dia, entregam no Kilamba?"
        cliente.dizer(pergunta, rotulo="pergunta do primeiro contacto (sai o aviso)")
        antes = len(cliente.respostas_do_agente())
        cliente.dizer(botao="continuar")
        guardada = esperar(
            lambda: bool(
                self.pilha.ler(
                    "SELECT 1 FROM platform.agent_messages WHERE contact_id = %s AND texto = %s",
                    cliente.contacto_id(),
                    pergunta,
                )
            )
            and len(cliente.respostas_do_agente()) > antes,
        )
        if not guardada:
            raise InvarianteViolada("I1: a pergunta do primeiro contacto nunca chegou ao assistente")
        cliente.exigir_substitutas()

    def test_02_pedido_de_humano(self) -> None:
        """«Quero falar com uma pessoa»: passagem aberta, conversa no Chatwoot, saida util."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        passagem = self._pedir_humano(cliente)
        if self.pilha.chatwoot.conversa_da_passagem(passagem) is None:
            raise InvarianteViolada("a passagem nao abriu conversa no Chatwoot")
        cliente.dizer("ainda ai esta alguem?", rotulo="texto em humano (espelho)")
        cliente.exigir_substitutas()

    def test_03_segundo_pedido_depois_de_uma_passagem_fechada(self) -> None:
        """O segundo pedido da conversa abre outra passagem (colisao do `handoff_id`)."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        primeira = self._pedir_humano(cliente)
        codigo = self.pilha.chatwoot.resolver(self.pilha.porta_do_hnd, semente.TENANT, self.pilha.segredo_do_bot, primeira)
        self.assertLess(codigo, 300, f"o HND recusou o resolvido ({codigo}){self._diagnostico()}")
        if not esperar(lambda: cliente.modo() == "bot", 30):
            raise InvarianteViolada(f"o resolvido nao devolveu a conversa ao assistente (modo {cliente.modo()!r})")
        segunda = self._pedir_humano(cliente)
        if segunda == primeira:
            raise InvarianteViolada("o segundo pedido reusou o `handoff_id` da passagem fechada")
        cliente.exigir_substitutas()

    # KAM-333: com o Chatwoot fora, a passagem degrada e a conversa fica em `pausada`
    # sem humano nem prazo: o `MSG_DEGRADADO` nao leva botoes e a mensagem seguinte
    # recebe o aviso de consentimento em vez de resposta. Correccao aprovada: o
    # degradado com botoes e a `pausada` sem humano a voltar ao assistente.
    @defeito("passagem degradada deixa a conversa em pausada sem saida")
    def test_04_chatwoot_em_baixo(self) -> None:
        """Com o Chatwoot fora, o pedido de uma pessoa degrada e a conversa nao fica presa."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        self.pilha.chatwoot.fora = True
        try:
            antes = len(cliente.aceites())
            cliente.dizer(PEDIDO_DE_HUMANO, rotulo="pedido de uma pessoa com o Chatwoot fora")
            degradado = cliente.aceites()[antes:]
            if not any((e.get("corpo") or {}).get("type") == "interactive" for e in degradado):
                raise InvarianteViolada("I2: a mensagem de degradacao nao ensina a sair (sem botoes)")
            respostas = len(cliente.respostas_do_agente())
            cliente.dizer("entao, alguem me responde?", rotulo="texto depois da degradacao")
            if not esperar(lambda: len(cliente.respostas_do_agente()) > respostas):
                raise InvarianteViolada(
                    f"I2: depois da degradacao o assistente nao volta a responder (modo {cliente.modo()!r})"
                )
        finally:
            self.pilha.chatwoot.fora = False
        cliente.exigir_substitutas()

    # KAM-333 e KAM-343: o «PARAR» nao descarta a resposta pendente (sai depois da
    # confirmacao) e a confirmacao promete «respondemos como antes» numa conversa que
    # fica calada. Correccao aprovada: descartar o pendente com registo, texto verdadeiro.
    @defeito("PARAR nao descarta o pendente e confirma com texto falso")
    def test_05_parar_a_meio_da_resposta(self) -> None:
        """«PARAR» antes de a resposta sair: sai a confirmacao, verdadeira, e mais nada."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        antes = len(cliente.aceites())
        cliente.escrever("Quanto custa a entrega?")
        parar = cliente.escrever("PARAR")
        cliente.exigir_saida([parar], antes, "PARAR a meio da resposta")
        time.sleep(10)  # a resposta pendente teria tempo de sair
        textos = cliente.textos()[antes:]
        if any(FRASE_FALSA_DO_PARAR in t for t in textos):
            raise InvarianteViolada(f"a confirmacao do PARAR promete o que nao acontece: {textos!r}")
        ultimo = cliente.textos()[-1].lower()
        if "parar" not in ultimo and "promo" not in ultimo:
            raise InvarianteViolada(f"a resposta pendente saiu depois da confirmacao do PARAR: {textos!r}")
        cliente.exigir_substitutas()

    # KAM-343: «cancelar» e «sair» estao em `PALAVRAS_DE_PARAR` (`parar.ts`): o
    # cliente que cancela um pedido revoga as promocoes e recebe a confirmacao do
    # PARAR. Correccao aprovada: tira-los da lista.
    @defeito("cancelar lido como PARAR")
    def test_06_cancelar_com_carrinho(self) -> None:
        """«Cancelar» e sobre o pedido, nao uma revogacao de promocoes.

        shortcut: a pilha nao tem COM, por isso o carrinho fica no estado do AGR e nao
        numa encomenda; revê-se quando o G1 levantar o COM.
        """
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.dizer("quero 2 sacos de arroz", rotulo="o pedido que enche o carrinho")
        antes = len(cliente.textos())
        cliente.dizer("Cancelar")
        novos = cliente.textos()[antes:]
        if any("promo" in texto.lower() for texto in novos):
            raise InvarianteViolada(f"I1: «Cancelar» foi lido como PARAR de promocoes: {novos!r}")
        revogou = self.pilha.ler(
            "SELECT 1 FROM platform.consent_event WHERE contact_id = %s AND NOT accepted", cliente.contacto_id()
        )
        if revogou:
            raise InvarianteViolada("«Cancelar» registou uma revogacao de consentimento")
        cliente.exigir_substitutas()

    # KAM-343: em `pausada`, o texto livre recebe de novo o aviso de consentimento,
    # que fala de dados e promocoes e nao diz que a conversa esta em pausa.
    # Correccao aprovada: um aviso de pausa proprio, com o «Continuar».
    @defeito("pausada responde com o aviso de consentimento")
    def test_07_pausada_com_texto_livre(self) -> None:
        """Em `pausada`, o texto livre recebe o aviso de pausa e o «Continuar» devolve ao assistente."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        # A pausa do assistente (`pausa_do_assistente`) vem de uma passagem degradada;
        # aqui poe-se o modo directamente, que e o que a jornada 4 nao garante.
        self.pilha.ler(
            "UPDATE platform.conversations SET mode = 'pausada' WHERE contact_id = %s RETURNING 1",
            cliente.contacto_id(),
        )
        antes = len(cliente.textos())
        cliente.dizer("ola, ainda estao ai?", rotulo="texto livre em pausada")
        if any(TEXTO_DO_AVISO in t for t in cliente.textos()[antes:]):
            raise InvarianteViolada("I2: a pausada respondeu com o aviso de consentimento e nao diz que esta em pausa")
        cliente.dizer(botao="continuar")
        if not esperar(lambda: cliente.modo() == "bot", 30):
            raise InvarianteViolada(f"o «Continuar» nao tirou a conversa de pausada (modo {cliente.modo()!r})")
        cliente.exigir_substitutas()

    # KAM-343: o `resolved` de uma passagem cuja conversa ja esta em `pausada` nao a
    # devolve ao assistente (a celula `pausada.handoff_resolvido` e `sem efeito`).
    # Correccao aprovada: o resolvido volta a `bot` tambem a partir de `pausada`.
    # **Fora daqui, de proposito:** a pausa de quem disse «PARAR» desde a ultima
    # passagem fica pausada (decisao 10 do #433, proposta a espera do fundador); a
    # jornada pausa a conversa sem «PARAR» para nao fixar uma decisao por tomar.
    @defeito("resolvido em pausada nao volta ao assistente")
    def test_08_resolvido_com_a_conversa_ja_em_pausada(self) -> None:
        """O agente fecha a passagem de uma conversa que, entretanto, ficou em `pausada`."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        passagem = self._pedir_humano(cliente)
        # A pausa do assistente (abuso, degradacao) poe-se pela base, como na 07.
        self.pilha.ler(
            "UPDATE platform.conversations SET mode = 'pausada' WHERE contact_id = %s RETURNING 1",
            cliente.contacto_id(),
        )
        codigo = self.pilha.chatwoot.resolver(self.pilha.porta_do_hnd, semente.TENANT, self.pilha.segredo_do_bot, passagem)
        if codigo >= 300:
            raise InvarianteViolada(f"o HND recusou o resolvido de uma conversa em pausada ({codigo})")
        if not esperar(lambda: cliente.modo() == "bot", 30):
            raise InvarianteViolada(f"I2: o resolvido nao devolveu a conversa ao assistente (modo {cliente.modo()!r})")
        cliente.dizer("bom dia", rotulo="texto depois do resolvido")
        cliente.exigir_substitutas()

    # KAM-343: o 10 e o 131030 da Graph nao sao definitivos na saida: a linha volta
    # a fila e repete, e ninguem fica a saber. Correccao aprovada: definitivos, com a
    # linha `failed` e o codigo, sem repeticao.
    @defeito("erro definitivo da Graph tratado como transitorio")
    def test_09_erro_definitivo_da_graph(self) -> None:
        """Um destinatario que a Graph recusa (131030, 10): falha uma vez, fica registado.

        A I1 nao se pode cumprir para quem a Graph recusa; o que se afirma e o que a
        loja ve: a linha da saida em `failed`, com o codigo, sem repeticoes.
        """
        # Sem `subTest`: dentro dele o `expectedFailure` engolia um erro do arnes.
        for numero, codigo in ((RECUSADO_131030, 131030), (RECUSADO_10, 10)):
            # Sem BSUID, para a saida escrever `to` e o Graph falso o recusar.
            cliente = Cliente(self.pilha, numero, com_bsuid=False)
            cliente.escrever("Ola")
            cliente.contacto_id()
            if not esperar(lambda: any(e == codigo and s == "failed" for s, e in cliente._saida())):
                raise InvarianteViolada(
                    f"a recusa {codigo} da Graph nao ficou registada como falha definitiva "
                    f"(saida: {cliente._saida()})"
                )
            tentativas = len(self.pilha.enviados_ao_graph(numero))
            time.sleep(10)
            if len(self.pilha.enviados_ao_graph(numero)) > tentativas:
                raise InvarianteViolada(f"a Graph recusou com {codigo} e a saida repetiu o envio")

    # KAM-333: quando o turno do AGR falha de vez o *job* fica em `failed` e o
    # cliente nao recebe nada. Correccao aprovada: uma mensagem final na falha
    # definitiva.
    @defeito("falha definitiva do AGR em silencio")
    def test_10_falha_do_agr_que_esgota_as_tentativas(self) -> None:
        """O AGR falha o turno de vez: o cliente recebe uma mensagem, nao o silencio."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        self.pilha.avariar_o_agr(400)
        try:
            cliente.dizer("Tem bolo de chocolate?", rotulo="pergunta com o AGR avariado")
        finally:
            self.pilha.reparar_o_agr()
        cliente.exigir_substitutas()

    def test_00_conversa_sa(self) -> None:
        """A linha de base: consentir e perguntar dao resposta. Se esta falha, o arnes falha."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.dizer("Que produtos tem?")
        cliente.exigir_substitutas()


if __name__ == "__main__":
    unittest.main()
