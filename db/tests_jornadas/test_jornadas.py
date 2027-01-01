"""As jornadas do cliente pela pilha inteira (KAM-346, E2; gate G1, so aviso).

Cada jornada e um contacto novo a falar com a loja de dev, pelos servicos reais
(`pilha.py`), e afirma as invariantes da E1 (`invariantes.py`) sobre o que lhe chega.
Uma jornada que falha hoje por um defeito do produto leva `@defeito("<nome>")`, com o
sitio do defeito no comentario: a correccao tira a marca no mesmo PR.

As jornadas correm pela ordem do nome; a que avaria o AGR repoe-no antes de sair.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import unittest
import uuid

from tests_jornadas.invariantes import ERRO_DO_ARNES, Cliente, InvarianteViolada, defeito, esperar
from tests_jornadas.partes import parte
from tests_jornadas.pilha import TEMPLATE_DE_RETOMA, TEXTO_DO_AVISO, parar_a_pilha, pedir, pilha

import ligacao
import semente_dev as semente

#: Os dois destinatarios que o Graph falso recusa sempre (`tools/meta-sim/src/graph.ts`).
RECUSADO_131030 = "999100000131"
RECUSADO_10 = "999100000010"
#: Os BSUIDs que o meta-sim recusa: sem BSUID a saida nem chega a rede (`NO_RECIPIENT`).
BSUID_RECUSADO = {RECUSADO_131030: "AO.000000000000999100000131", RECUSADO_10: "AO.000000000000999100000010"}

PEDIDO_DE_HUMANO = "quero falar com uma pessoa"

#: A frase da confirmacao do PARAR que promete o que nao acontece (`parar.ts`,
#: `TEXTO_DA_CONFIRMACAO_DO_PARAR`): a correccao aprovada tira-a.
FRASE_FALSA_DO_PARAR = "respondemos como antes"

#: O comeco das alternativas ao fim das 24 h, o de antes e o aprovado (`hnd_servidor.ts`,
#: `MSG_ALTERNATIVAS` e `TEXTOS_APROVADOS.alternativas`).
COMECO_DAS_ALTERNATIVAS = "Ainda não houve resposta de um colega"
#: A promessa do texto de antes que a conversa em `pausada` nao cumpre (KAM-353, D3): quem volta a
#: escrever recebe o aviso da pausa, e nao o assistente. O aprovado ja nao a faz.
PROMESSA_DAS_ALTERNATIVAS = "escrever-me outra vez por aqui"

#: O contador da saida que leva a desistencia e a janela fechada (`outbound/metricas.ts`).
CONTADOR_DA_SAIDA = "outbound_window_closed_total"
#: O que o alerta le desde o KAM-622, por destino.
CONTADOR_DO_ALERTA = "outbound_refused_total"


def load_tests(_carregador, ensaios, _padrao):
    """Nas partes 2 e 3 do G1 nao ha jornadas, nem a pilha delas."""
    return unittest.TestSuite() if parte() not in ("", "1") else ensaios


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

    def _pausar_sem_parar(self, cliente: Cliente) -> None:
        """A pausa do assistente (abuso, degradacao), posta pela base como na 07: sem «PARAR»."""
        self.pilha.ler(
            "UPDATE platform.conversations SET mode = 'pausada' WHERE contact_id = %s RETURNING 1",
            cliente.contacto_id(),
        )

    def _envelhecer(self, cliente: Cliente) -> None:
        """A ultima mensagem do cliente passa a ser de ha 25 h (a janela anda com ela: `conversations_janela_ck`)."""
        self.pilha.ler(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            "window_expires_at = now() - interval '1 hour' WHERE contact_id = %s RETURNING 1",
            cliente.contacto_id(),
        )

    @contextlib.contextmanager
    def _janela_fechada(self, cliente: Cliente):
        """Enquanto dura, a janela da conversa do cliente fica fechada, mesmo depois de ele escrever.

        Um *trigger* de ensaio na base reescreve a entrada como de ha 25 h a cada actualizacao
        da conversa: e a forma de levar uma resposta ate a saida com a janela da Meta fechada.
        """
        contacto = str(uuid.UUID(cliente.contacto_id()))
        cursor = self.pilha.admin.cursor()
        # O de uma corrida morta a meio (SIGKILL) sai primeiro: senao o CREATE TRIGGER falhava.
        cursor.execute("DROP TRIGGER IF EXISTS kamba_jornada_janela_fechada ON platform.conversations")
        cursor.execute(
            "CREATE OR REPLACE FUNCTION platform.kamba_jornada_janela_fechada() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN NEW.last_inbound_at := now() - interval '25 hours'; "
            "NEW.window_expires_at := now() - interval '1 hour'; RETURN NEW; END $$"
        )
        cursor.execute(
            "CREATE TRIGGER kamba_jornada_janela_fechada BEFORE UPDATE ON platform.conversations "
            f"FOR EACH ROW WHEN (NEW.contact_id = '{contacto}') "
            "EXECUTE FUNCTION platform.kamba_jornada_janela_fechada()"
        )
        try:
            self._envelhecer(cliente)
            yield
        finally:
            cursor.execute("DROP TRIGGER IF EXISTS kamba_jornada_janela_fechada ON platform.conversations")
            cursor.execute("DROP FUNCTION IF EXISTS platform.kamba_jornada_janela_fechada()")

    # ------------------------------------------------------------ as jornadas

    # KAM-343: o «Continuar» do primeiro contacto regista o consentimento e a pergunta
    # que trouxe o aviso nunca chega ao AGR (`chr.ts`, o gate do passo 5c devolve o
    # aviso e o evento nao e reentregue). Correccao aprovada a 2026-12-14.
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

    # KAM-333: com o Chatwoot fora, a passagem degrada e a conversa ficava em `pausada`
    # sem humano nem prazo. Corrigido no #432 (decisao 2A): a pausa da degradacao
    # volta ao assistente quando o cliente escreve. O G1 do 5cb1a16d mostrou-a a passar.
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
    # fica calada. Correccao aprovada, entregue no #432/#433: descartar o pendente com registo, texto verdadeiro.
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
    # PARAR. Correccao aprovada, entregue no #432/#433: tira-los da lista.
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
    # Correccao aprovada, entregue no #432/#433: um aviso de pausa proprio, com o «Continuar».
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
    # Correccao aprovada, entregue no #432/#433: o resolvido volta a `bot` tambem a partir de `pausada`.
    # **Fora daqui, de proposito:** a pausa de quem disse «PARAR» desde a ultima
    # passagem fica pausada (decisao 10 do #433, proposta a espera do fundador); a
    # jornada pausa a conversa sem «PARAR» para nao fixar uma decisao por tomar.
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
    # a fila e repete, e ninguem fica a saber. Correccao aprovada, entregue no #432/#433: definitivos, com a
    # linha `failed` e o codigo, sem repeticao.
    def test_09_erro_definitivo_da_graph(self) -> None:
        """Um destinatario que a Graph recusa (131030, 10): falha uma vez, fica registado.

        A I1 nao se pode cumprir para quem a Graph recusa; o que se afirma e o que a
        loja ve: a linha da saida em `failed`, com o codigo, sem repeticoes.
        """
        # KAM-353 (P6): cada desistencia deixa rasto e conta para o alerta `envio_desistido_pela_graph`.
        desistidas = self.pilha.contador(CONTADOR_DA_SAIDA, "SEND_FAILED")
        no_alerta = self.pilha.contador(CONTADOR_DO_ALERTA, "cliente", "destino")
        # Sem `subTest`: dentro dele o `expectedFailure` engolia um erro do arnes.
        for numero, codigo in ((RECUSADO_131030, 131030), (RECUSADO_10, 10)):
            # Com o BSUID que o Graph falso recusa: sem BSUID a saida recusa antes da rede.
            cliente = Cliente(self.pilha, numero, utilizador=BSUID_RECUSADO[numero])
            cliente.escrever("Ola")
            cliente.contacto_id()
            if not esperar(lambda: any(e == codigo and s == "failed" for s, e in cliente._saida())):
                raise InvarianteViolada(
                    f"a recusa {codigo} da Graph nao ficou registada como falha definitiva "
                    f"(saida: {cliente._saida()})"
                )
            tentativas = len(self.pilha.enviados_ao_graph(numero, cliente.utilizador))
            time.sleep(10)
            if len(self.pilha.enviados_ao_graph(numero, cliente.utilizador)) > tentativas:
                raise InvarianteViolada(f"a Graph recusou com {codigo} e a saida repetiu o envio")
        # Exactamente duas: o 131030 e o 10 sao `corrigir`, sem reenvio; uma a mais era dupla contagem.
        contadas = self.pilha.contador(CONTADOR_DA_SAIDA, "SEND_FAILED") - desistidas
        if contadas != 2:
            raise InvarianteViolada(f"P6: duas recusas definitivas da Graph e {contadas:.0f} contada(s)")
        # KAM-622: o G2 deixou de provar o contador que o alerta le, porque so envia ao destino ficticio.
        # Prova-se aqui, com a forma de um BSUID de cliente e a pilha inteira.
        contadas = self.pilha.contador(CONTADOR_DO_ALERTA, "cliente", "destino") - no_alerta
        if contadas != 2:
            raise InvarianteViolada(f"P6: duas recusas a clientes e {contadas:.0f} contada(s) para o alerta")

    # KAM-333: quando o turno do AGR falha de vez o *job* fica em `failed` e o
    # cliente nao recebe nada. Correccao aprovada, entregue no #432/#433: uma mensagem final na falha
    # definitiva.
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

    # KAM-353 (I1, D4): uma resposta livre com a janela de 24 h fechada nao sai (a Meta so aceita um
    # *template*). Sem *template* aprovado, o minimo e o rasto e o alerta: o contador sobe.
    def test_11_janela_fechada_deixa_rasto(self) -> None:
        """A resposta que a janela fechada recusa conta para o alerta `resposta_com_janela_fechada`."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        recusadas = self.pilha.contador(CONTADOR_DA_SAIDA, "WINDOW_CLOSED")
        with self._janela_fechada(cliente):
            cliente.escrever("Tem bolo de chocolate?")
            if not esperar(lambda: self.pilha.contador(CONTADOR_DA_SAIDA, "WINDOW_CLOSED") > recusadas):
                raise InvarianteViolada(
                    f"I1/P6: a resposta com a janela fechada nao deixou rasto (saida: {cliente._saida()})"
                )

    # KAM-354 (D4 do KAM-353): fora da janela so sai um *template* aprovado pela Meta. Com a flag
    # `KAMBA_TEMPLATE_RETOMAR` e a linha `approved` do *tenant*, a resposta recusada leva o
    # `retomar_conversa`. A linha semeia-se aqui: e a que o ambiente tem depois da aprovacao.
    def test_12_janela_fechada_sem_template(self) -> None:
        """Com a janela fechada, a pergunta do cliente tem uma saida util (um *template*)."""
        nome, idioma = TEMPLATE_DE_RETOMA.split(":")
        self.pilha.admin.cursor().execute(
            "INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) "
            "VALUES (%s, %s, %s, 'utility', 'approved', 'kam354-jornada') ON CONFLICT DO NOTHING",
            (semente.TENANT, nome, idioma),
        )
        cliente = Cliente(self.pilha)
        cliente.consentir()
        with self._janela_fechada(cliente):
            cliente.dizer("Tem bolo de chocolate?", rotulo="pergunta com a janela fechada")
        enviados = self.pilha.ler(
            "SELECT 1 FROM platform.outbound_messages WHERE contact_id = %s AND template_name = %s "
            "AND state IN ('sent', 'delivered', 'read')",
            cliente.contacto_id(),
            nome,
        )
        if not enviados:
            raise InvarianteViolada(f"I1: a saida util nao foi o template {nome} (saida: {cliente._saida()})")

    # KAM-353, D1 do fundador (2026-12-15), atras da flag `KAMBA_PAUSA_COM_PRAZO`: a pausa do
    # assistente (abuso, degradacao) volta a `bot` 24 h depois da ultima mensagem do cliente.
    def test_13_pausa_com_prazo(self) -> None:
        """Com a flag, a volta do lote devolve ao assistente a pausa vencida."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        self._pausar_sem_parar(cliente)
        self._envelhecer(cliente)
        self.pilha.volta_dos_modos(prazo_da_pausa=True)
        if cliente.modo() != "bot":
            raise InvarianteViolada(f"I2: a pausa vencida nao voltou ao assistente (modo {cliente.modo()!r})")

    # KAM-353, D1 do fundador (2026-12-15): a flag vem ligada por omissao em `staging`, e a pilha
    # arranca como `staging`. Era `@defeito("pausa_sem_prazo")`: sem prazo, so o «Continuar» saia.
    def test_14_a_pausa_tem_prazo_por_omissao(self) -> None:
        """Com o ambiente de `staging`, a volta do lote devolve ao assistente a pausa vencida."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        self._pausar_sem_parar(cliente)
        self._envelhecer(cliente)
        self.pilha.volta_dos_modos()
        if cliente.modo() != "bot":
            raise InvarianteViolada(f"I2: a pausa nao tem prazo (modo {cliente.modo()!r} passadas 25 h)")

    # Decisao 10 (#433): a pausa do «PARAR» so sai pelo «Continuar» do cliente, com prazo ou sem ele.
    def test_15_o_prazo_nao_toca_no_parar(self) -> None:
        """Com a flag ligada, a pausa de quem disse «PARAR» fica, passadas 25 h."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.dizer("PARAR")
        if not esperar(lambda: cliente.modo() == "pausada", 30):
            raise AssertionError(f"o «PARAR» nao pausou a conversa (modo {cliente.modo()!r})")
        self._envelhecer(cliente)
        self.pilha.volta_dos_modos(prazo_da_pausa=True)
        if cliente.modo() != "pausada":
            raise InvarianteViolada(f"decisao 10: o prazo reactivou uma pausa do «PARAR» (modo {cliente.modo()!r})")

    # KAM-353, D3 do fundador (2026-12-15): as alternativas de antes prometiam «escrever-me outra
    # vez por aqui», e quem o fazia, com a conversa em `pausada`, recebia o aviso da pausa e nao o
    # assistente. O texto aprovado sai com `KAMBA_TEXTOS_DA_PAUSA`, ligada em `staging` e na pilha.
    # Era `@defeito("alternativas_prometem_resposta")`.
    def test_16_as_alternativas_dizem_o_que_acontece(self) -> None:
        """Depois das alternativas, o que o texto promete a quem volta a escrever acontece."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        passagem = self._pedir_humano(cliente)
        # A passagem abriu ha 25 h sem colega: a volta pausa a conversa e o HND manda as alternativas.
        self.pilha.ler(
            "UPDATE platform.handoffs SET opened_at = now() - interval '25 hours' WHERE handoff_id = %s RETURNING 1",
            passagem,
        )
        self.pilha.volta_dos_modos(prazo_da_pausa=False, passagens=True)

        def alternativas() -> list[str]:
            return [t for t in cliente.textos() if t.startswith(COMECO_DAS_ALTERNATIVAS)]

        if not esperar(lambda: bool(alternativas())):
            raise AssertionError(f"as alternativas nao chegaram ao cliente (modo {cliente.modo()!r})")
        respostas = len(cliente.respostas_do_agente())
        cliente.dizer("ola, ainda ai?", rotulo="texto depois das alternativas")
        if PROMESSA_DAS_ALTERNATIVAS in alternativas()[-1] and not esperar(
            lambda: len(cliente.respostas_do_agente()) > respostas, 30
        ):
            raise InvarianteViolada(
                f"I2: as alternativas prometem o assistente e a conversa ficou em {cliente.modo()!r}"
            )
        cliente.exigir_substitutas()

    def test_17_uma_conversa_presa_nao_para_a_entrada(self) -> None:
        """KAM-466: com a tranca de uma conversa presa, as outras sao atendidas e a dela nao se perde nem se repete."""
        presa = Cliente(self.pilha)
        presa.consentir()
        presa.quieto()
        # O contacto fixa-se antes de outro cliente nascer.
        contacto = presa.contacto_id()
        tenant = str(self.pilha.ler("SELECT tenant_id FROM platform.contacts WHERE contact_id = %s", contacto)[0][0])
        antes = len(presa.aceites())
        dono = ligacao.ligar("admin")
        self.addCleanup(dono.close)
        dono.autocommit = True
        # A tranca do assistente durante um turno (`SQL_TRANCAR_CONVERSA`), que aqui ninguem solta.
        dono.cursor().execute(
            "SELECT pg_advisory_lock(hashtextextended(%s || ':' || %s, 0))", (tenant, contacto)
        )
        presa.escrever("PARAR")
        if not esperar(lambda: len(presa.aceites()) > antes):
            raise InvarianteViolada("a confirmacao do «PARAR» nao saiu")
        outro = Cliente(self.pilha)
        outro.dizer("Ola", rotulo="outro cliente, com a conversa do primeiro presa")
        self.assertEqual(presa.modo(), "bot", "a tranca ainda esta presa")

        dono.cursor().execute("SELECT pg_advisory_unlock_all()")
        if not esperar(lambda: presa.modo() == "pausada", 90):
            raise InvarianteViolada("o «PARAR» perdeu-se com a espera pela tranca")
        presa.quieto()
        self.assertEqual(len(presa.aceites()) - antes, 1, "uma so confirmacao, apesar da repeticao")

    @contextlib.contextmanager
    def _hnd_sem_ligacoes(self):
        """Enquanto dura, o HND nao tem ligacao livre a base (KAM-579).

        Rascunhos da mesma conversa esperam todos pela tranca dela (`SQL_TRANCAR_RASCUNHO`), cada um com a sua ligacao.
        """
        outro = Cliente(self.pilha)
        outro.consentir()
        outro.quieto()
        tenant, contacto, conversa = map(str, self.pilha.ler(
            "SELECT tenant_id, contact_id, id FROM platform.conversations WHERE contact_id = %s", outro.contacto_id())[0])
        dono = ligacao.ligar("admin")
        self.addCleanup(dono.close)
        dono.autocommit = True
        dono.cursor().execute(
            "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (f"kam377:rascunho:{tenant}:{conversa}",)
        )
        corpo = json.dumps({"tenant_id": tenant, "contact_id": contacto, "conversation_id": conversa,
                            "draft_id": uuid.uuid4().hex * 2, "texto": "rascunho do ensaio"}).encode()
        cabecalhos = {"content-type": "application/json",
                      "x-kamba-interno": self.pilha.ambiente["KAMBA_SECRET_AGR_INTERNAL_TOKEN"]}
        acabou = threading.Event()

        def ocupar() -> None:
            while not acabou.is_set():
                pedir("POST", self.pilha.porta_do_hnd, "/internal/rascunho", corpo, cabecalhos)

        # Mais do que as ligacoes do HND (`LIGACOES`): a que se solta e logo tomada.
        fios = [threading.Thread(target=ocupar, daemon=True) for _ in range(12)]
        for fio in fios:
            fio.start()
        a_espera = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
        try:
            if not esperar(lambda: self.pilha.ler(a_espera)[0][0] >= 8, 15):
                raise AssertionError(f"o ensaio nao ocupou as ligacoes do HND{self._diagnostico()}")
            yield
        finally:
            acabou.set()
            dono.cursor().execute("SELECT pg_advisory_unlock_all()")
            for fio in fios:
                fio.join(20)

    def test_18_o_pedido_de_uma_pessoa_nao_se_perde_com_a_base_ocupada(self) -> None:
        """KAM-579: sem ligacao livre no HND, o pedido fica na fila e o colega recebe-o quando a base volta."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.quieto()
        recusas = lambda: sum(p.texto().count("handoff_indisponivel") for p in self.pilha.processos)  # noqa: E731
        antes = recusas()
        with self._hnd_sem_ligacoes():
            cliente.escrever(PEDIDO_DE_HUMANO)
            if not esperar(lambda: recusas() > antes, 60):
                raise AssertionError(f"o ensaio nao provocou a falha{self._diagnostico()}")
            self.assertEqual(self._passagens(cliente), [], "o ensaio nao vale: a passagem guardou-se")
        if not esperar(lambda: bool(self._passagens(cliente)), 90):
            raise InvarianteViolada("I1: o pedido de uma pessoa perdeu-se, e ninguem da loja sabe dele")
        passagem = str(self._passagens(cliente)[-1][0])
        # Se a pausa tambem nao entrou, a abertura espera 3 min pela conversa antes de avancar (KAM-466).
        if not esperar(lambda: self.pilha.chatwoot.conversa_da_passagem(passagem) is not None, 300):
            raise InvarianteViolada("I1: a passagem ficou guardada e nao chegou ao colega")
        if not esperar(lambda: cliente.modo() == "humano", 30):
            raise InvarianteViolada(f"a conversa nao passou para o colega (modo {cliente.modo()!r})")
        cliente.quieto()
        self.assertEqual(len(self._passagens(cliente)), 1, "uma so passagem")

    @contextlib.contextmanager
    def _pausa_que_falha(self, cliente: Cliente):
        """Enquanto dura, a base recusa por a conversa deste cliente em `pausada` (KAM-620).

        E o que se ve quando a pausa pedida pelo assistente esgota a espera pela tranca: a conversa fica em `bot`.
        """
        contacto = str(uuid.UUID(cliente.contacto_id()))
        cursor = self.pilha.admin.cursor()
        largar = ("DROP TRIGGER IF EXISTS kamba_jornada_sem_pausa ON platform.conversations",
                  "DROP FUNCTION IF EXISTS platform.kamba_jornada_sem_pausa()")
        for instrucao in largar:
            cursor.execute(instrucao)
        cursor.execute(
            "CREATE FUNCTION platform.kamba_jornada_sem_pausa() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RAISE EXCEPTION 'ensaio: a pausa nao entra'; END $$"
        )
        cursor.execute(
            "CREATE TRIGGER kamba_jornada_sem_pausa BEFORE UPDATE OF mode ON platform.conversations "
            f"FOR EACH ROW WHEN (NEW.contact_id = '{contacto}' AND NEW.mode = 'pausada') "
            "EXECUTE FUNCTION platform.kamba_jornada_sem_pausa()"
        )
        try:
            yield
        finally:
            for instrucao in largar:
                cursor.execute(instrucao)

    def test_19_quem_continua_com_o_assistente_nao_e_passado_a_um_colega(self) -> None:
        """KAM-620: com o Chatwoot em baixo e a pausa por entrar, o «Continuar» cancela a passagem."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.quieto()
        self.pilha.chatwoot.fora = True
        with self._pausa_que_falha(cliente):
            antes = len(cliente.aceites())
            cliente.dizer(PEDIDO_DE_HUMANO, rotulo="pedido de uma pessoa com o Chatwoot fora")
            com_botoes = lambda: any(  # noqa: E731
                (e.get("corpo") or {}).get("type") == "interactive" for e in cliente.aceites()[antes:])
            if not esperar(com_botoes):
                raise InvarianteViolada("I2: a mensagem de degradacao nao saiu")
            self.assertEqual(cliente.modo(), "bot", "o ensaio nao vale: a pausa entrou")
            [(passagem, estado)] = self._passagens(cliente)
            self.assertEqual(estado, "degraded", "o ensaio nao vale: a passagem nao degradou")
            cliente.dizer(botao="continuar")
        # Passados tres minutos a passagem abre-se a partir do `bot` (KAM-466). Aqui faz-se de conta que passaram.
        self.pilha.ler(
            "UPDATE platform.handoffs SET opened_at = opened_at - interval '4 minutes' WHERE handoff_id = %s RETURNING 1",
            passagem,
        )
        self.pilha.chatwoot.fora = False
        # A passagem reaberta continua `degraded` na base: o que mostra que abriu e a conversa no Chatwoot.
        no_chatwoot = lambda: self.pilha.chatwoot.conversa_da_passagem(str(passagem))  # noqa: E731
        if not esperar(lambda: self._passagens(cliente)[0][1] != "degraded" or no_chatwoot() is not None, 300):
            raise AssertionError(f"a passagem nunca se resolveu{self._diagnostico()}")
        cliente.quieto()
        self.assertIsNone(no_chatwoot(), "quem continuou com o assistente foi passado a um colega")
        self.assertEqual(self._passagens(cliente)[0][1], "cancelled")
        self.assertEqual(cliente.modo(), "bot", "a conversa saiu das maos de quem escolheu o assistente")

    # KAM-635, decisao do fundador de 2027-01-01: «continuar» escrito, depois do aviso de pausa, vale o botao. E quem
    # nunca escolhe acaba com a loja, que le que ninguem a pediu, e o botao antigo responde em vez de ficar mudo.
    def test_20_retomar_por_escrito_depois_do_parar(self) -> None:
        """Depois do «PARAR», «continuar» escrito devolve ao assistente, e um botao sem efeito tem resposta."""
        cliente = Cliente(self.pilha)
        cliente.consentir()

        def parar() -> None:
            cliente.dizer("PARAR", rotulo="PARAR")
            if not esperar(lambda: cliente.modo() == "pausada", 30):
                raise AssertionError(f"o «PARAR» nao pausou a conversa (modo {cliente.modo()!r})")

        parar()
        cliente.dizer("continuar", rotulo="continuar sem aviso de pausa")
        self.assertEqual(cliente.modo(), "pausada", "retomou sem o aviso de pausa a frente")
        cliente.dizer("Continuar.", rotulo="continuar depois do aviso")
        if not esperar(lambda: cliente.modo() == "bot", 30):
            raise InvarianteViolada(f"I2: «continuar» escrito nao tirou a conversa de pausada (modo {cliente.modo()!r})")
        parar()
        for texto in ("ola", "ainda estao ai?", "quero continuar a compra"):
            cliente.dizer(texto, rotulo=texto)
        if not esperar(lambda: cliente.modo() == "humano", 30):
            raise InvarianteViolada(f"I2: o tecto dos avisos nao passou a conversa (modo {cliente.modo()!r})")
        motivos = [m for (m,) in self.pilha.ler(
            "SELECT h.motivo FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
            "WHERE c.contact_id = %s", cliente.contacto_id())]
        self.assertEqual(motivos, ["sem_escolha_no_aviso"], "a loja le que o cliente pediu uma pessoa")
        antes = len(cliente.textos())
        cliente.dizer(botao="continuar", rotulo="Continuar com a loja a responder")
        if not esperar(lambda: any("já está com a loja" in t for t in cliente.textos()[antes:]), 30):
            raise InvarianteViolada("I3: o botao tocado com a loja a responder ficou mudo")
        self.assertEqual(cliente.modo(), "humano")

    def test_00_conversa_sa(self) -> None:
        """A linha de base: consentir e perguntar dao resposta. Se esta falha, o arnes falha."""
        cliente = Cliente(self.pilha)
        cliente.consentir()
        cliente.dizer("Que produtos tem?")
        cliente.exigir_substitutas()


if __name__ == "__main__":
    unittest.main()
