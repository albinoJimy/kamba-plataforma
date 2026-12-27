"""O guiao da medicao do meio de pagamento (`tools/k3s_staging/pagamento.py`) contra a base, com o COM de producao.

O ensaio do guiao com um no falso (`tools/k3s_staging/tests/test_pagamento.py`) nao fala com a base nem conhece os textos
do AGR, e a primeira medicao em `staging` parou por um defeito do guiao (2026-12-24, KAM-400). Aqui o SQL dele corre na
base, as definicoes e as encomendas passam pelo COM, e o cliente ouve os textos verdadeiros do AGR. O que se finge e o
cluster, o grafo do AGR e o PAY, que cobra pela mesma porta do *ledger*. O que sai por evento chega tarde, como a um numero
que a Meta recusa: so a quem espera o que o AGR espera por uma entrega (a segunda medicao parou ai).
"""

from __future__ import annotations

import base64
import json
import sys
import time
import types
import uuid
from pathlib import Path

import loja_staging
from tests import factories
from tests_entrada.encomendas import EncomendasDoCom
from tests_entrada.test_meios_de_pagamento import MEIOS

RAIZ = Path(__file__).resolve().parents[2]
for _caminho in (RAIZ / "tools", RAIZ / "libs" / "py-core" / "src", RAIZ / "services" / "agr" / "src"):
    if str(_caminho) not in sys.path:
        sys.path.insert(0, str(_caminho))

from k3s_staging import carrinho, consulta, jornada, pagamento, stock  # noqa: E402
from kamba_agr.eventos import handlers  # noqa: E402
from kamba_agr.eventos.consultas import TECTO_DA_ESPERA_S  # noqa: E402
from kamba_agr.eventos.encomenda import ler_resposta  # noqa: E402
from kamba_agr.validador.normalizacao import kz_display  # noqa: E402
from kamba_agr.verticais.vendedor.comprovativo_do_cliente import TEXTOS as TEXTOS_DO_FICHEIRO  # noqa: E402
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENCOMENDA  # noqa: E402
from kamba_agr.verticais.vendedor.textos import TEXTOS_DOS_MEIOS as TEXTOS  # noqa: E402

#: O tecto (KAM-492), com folga para a entrega e para o registo.
DEMORA_S = TECTO_DA_ESPERA_S + 40
METODOS = {"transferencia": "manual", "numerario_loja": "cod"}
NOMES = {"transferencia": "transferência bancária", "numerario_loja": "numerário na loja"}

#: O que no `com` deste ensaio nao e `ligada`: a identificacao do cliente (KAM-394) fica por ligar.
DO_POD = {"COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_IDENTIFICACAO_DO_CLIENTE": ""}


class Falhou(Exception):
    pass


class MedicaoNaBase(EncomendasDoCom):
    """O que as medicoes do pagamento partilham (KAM-400, KAM-401). Quem herda diz o guiao e a entrada."""

    guiao = pagamento.MEDICAO
    entrada = "medir_o_meio"

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_MEIOS_DE_PAGAMENTO": MEIOS, "KAMBA_DEFINICOES_DA_LOJA": "ligada", **segredos})

    def nova_loja(self) -> None:
        """Como a de ensaio em `staging`: so a conta manual, com instrucoes, e o dono que confirma."""
        super().nova_loja()
        self.passos: dict[str, bool] = {}
        self.por_sair: list[str] = []
        factories.confianca(self.cursor, self.tenant)
        self.cursor.execute("UPDATE platform.entitlements SET limites = %s::jsonb WHERE tenant_id = %s",
                            (json.dumps(loja_staging.LIMITES), self.tenant))
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo', 'Transfira para a conta de ensaio.') RETURNING id", (self.tenant,))
        self.conta = self.cursor.fetchone()[0]
        self.dono = factories.contacto(self.cursor, self.tenant)
        self.cursor.execute("INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) VALUES (%s, %s, 'dono')",
                            (self.tenant, self.dono))
        self.canal = factories.canal(self.cursor, self.tenant, estado="ativo")
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, 'bot', now(), now() + interval '24 hours')", (self.tenant, self.contacto, self.canal))

    # ----------------------------------------------------- o AGR e o PAY, fingidos

    def dizer(self, texto: str, *opcoes: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, criado_at) "
            "SELECT tenant_id, %s, contact_id, id, 'whatsapp', %s, %s::jsonb, clock_timestamp() FROM platform.conversations "
            " WHERE tenant_id = %s",
            (uuid.uuid4().hex, texto, json.dumps([{"id": o, "titulo": o[:20]} for o in opcoes]), self.tenant))

    def por_evento(self, texto: str) -> None:
        self.por_sair.append(texto)

    def esperar(self, condicao, segundos: int = 0):
        if segundos >= DEMORA_S:
            while self.por_sair:
                self.dizer(self.por_sair.pop(0))
        return condicao()

    def facto(self, cobranca: str, tipo: str) -> None:
        self.cursor.execute(
            "SELECT * FROM set_config('app.tenant_id', %s, false), platform.append_payment_event(p_charge_id => %s, "
            " p_tipo_evento => %s, p_account_id => %s, p_valor_minor => %s, p_authn_method => 'sistema', p_authn_ok => true, "
            " p_decisao => 'informativo', p_actor_kind => 'provider', p_payload => '{}'::jsonb)",
            (self.tenant, cobranca, tipo, self.conta, self.total))

    def cobrar(self, meio: str) -> None:
        if self.cobranca:
            self.facto(self.cobranca, "cobranca_cancelada")
        self.cobranca = str(uuid.uuid4())
        self.tentativa += 1
        self.cursor.execute(
            "INSERT INTO platform.payment_charges (id, tenant_id, account_id, order_id, provider, metodo, amount_minor, "
            " tentativa, valid_until) VALUES (%s, %s, %s, %s, 'manual', %s, %s, %s, now() + interval '1 day')",
            (self.cobranca, self.tenant, self.conta, self.encomenda["orderId"], METODOS[meio], self.total, self.tentativa))
        self.facto(self.cobranca, "referencia_emitida")
        if meio == "numerario_loja":
            self.por_evento(f"{handlers.TEXTOS_DO_NUMERARIO[meio]}\n{handlers.TEXTO_DO_VALOR_EM_NUMERARIO} {kz_display(self.total)}")
        else:
            self.por_evento(f"Transfira para a conta de ensaio.\n{handlers.TEXTO_DO_VALOR_MANUAL} {kz_display(self.total)}")

    def declarar(self, cobranca: str) -> None:
        self.cursor.execute(
            "SELECT * FROM set_config('app.tenant_id', %s, false), platform.manual_declarar(%s, %s, %s, NULL)",
            (self.tenant, cobranca, self.contacto, uuid.uuid4().hex))

    def receber(self, mensagem: dict) -> None:
        if mensagem["type"] == "text":
            if mensagem["text"]["body"] == "quero o comprovativo":
                self.dizer("O pedido está pago.", f"comprovativo:{self.numero()}")
                return
            if "paguei" in mensagem["text"]["body"]:
                self.declarar(self.cobranca)
                self.dizer("Obrigado. A loja vai confirmar.")
                return
            self.corpo = self.confirmacao()
            rascunho = {k: self.corpo[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
            self.meios = self.chamar("propose-cart", {**rascunho, "com_meios": True})[1]["valor"]["meios"]
            um_so = TEXTOS["unico"].format(meio=NOMES[self.meios[0]]) if len(self.meios) == 1 else ""
            self.dizer(f"O seu pedido. {um_so}", "confirm:c1", "cart:mudar")
            return
        if mensagem["type"] == "image":
            self.cursor.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (self.cobranca,))
            if self.cursor.fetchone()[0] == "paga":
                self.dizer(TEXTOS_DO_FICHEIRO["ficheiro_ja_paga"].format(numero=self.numero()), "img:procurar", "falar_com_humano")
                return
            self.dizer(TEXTOS_DO_FICHEIRO["adiado"].format(numero=self.numero()))
            return
        toque = mensagem["interactive"]
        prefixo, meio, *_ = [*toque[toque["type"]]["id"].split(":"), ""]
        if prefixo == "comprovativo":
            self.dizer(TEXTOS_DA_ENCOMENDA["pedido_nao_encontrado"] if self.de_outro else self.lida.comprovativo)
            return
        if prefixo == "paguei":
            self.cursor.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (meio,))
            if self.cursor.fetchone()[0] == "paga":
                self.dizer(TEXTOS_DO_FICHEIRO["paga"].format(numero=self.numero()))
                return
            self.declarar(meio)
            self.dizer(TEXTOS_DO_FICHEIRO["declarado_com_pedido"])
            return
        if prefixo == "confirm":
            self.dizer(TEXTOS["qual_meio"], *(f"meio:{m}:c1" for m in self.meios))
        elif self.encomenda is None:
            self.encomenda = self.criar({**self.corpo, "meio_pagamento": meio})
            self.total = int(self.corpo["total_esperado_minor"])
            self.dizer("Pedido registado.")
            self.cobrar(meio)
        else:
            codigo, _ = self.chamar("change-payment-method", {"order_id": self.encomenda["orderId"],
                                                              "contact_id": self.contacto, "meio": meio})
            if codigo != 200:  # como o `_qual` do AGR: so sobra o meio que o pedido ja tem
                self.dizer(TEXTOS["nao_ha_outra"])
                return
            self.dizer(TEXTOS["mudou"].format(meio=NOMES[meio]))
            self.cobrar(meio)

    def passar(self, de: str, para: str, e_mais: str = "", *, colunas: str = "", causa: str = "ensaio") -> None:
        """O que o COM faz ao evento do PAY: a encomenda e o registo dela, na mesma transaccao."""
        self.cursor.execute(
            "DO $$ DECLARE v platform.orders_mirror; BEGIN "
            f"UPDATE platform.orders_mirror SET estado = '{para}', version = version + 1{colunas} "
            f" WHERE id = '{self.encomenda['orderId']}' RETURNING * INTO v; "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind, evento_id) "
            f" VALUES (v.tenant_id, v.id, '{de}', '{para}', v.version, '{causa}', 'sistema', "
            f" (SELECT max(event_id::text) FROM platform.events_outbox WHERE tenant_id = v.tenant_id AND tipo = '{causa}')); "
            f"{e_mais} END $$")

    def aviso_de_pago(self) -> str:
        """O que o AGR diz a encomenda paga, pela leitura e pelos textos de producao (KAM-407)."""
        self.passar("criada", "aguarda_pagamento")
        self.passar("aguarda_pagamento", "paga",
                    "INSERT INTO platform.events_consumed (consumer, event_id, tenant_id, agregado_tipo, agregado_id, "
                    "agregado_seq) SELECT 'com', event_id, tenant_id, 'order', event_id::text, 1 FROM platform.events_outbox "
                    " WHERE tenant_id = v.tenant_id AND tipo = 'payment.manual_confirmed';", causa="payment.manual_confirmed",
                    colunas=", paga_at = now(), paga_via = 'manual_auditado'")
        codigo, resposta = self.chamar("order-payment-reference", {"order_id": self.encomenda["orderId"]})
        self.assertEqual(codigo, 200, resposta)
        self.lida = ler_resposta(resposta["valor"], self.encomenda["orderId"], comprovativo=True)
        return handlers.texto_do_pagamento(self.lida)

    # ------------------------------------------------------------ o que o guiao ve

    def sql(self, texto: str) -> list[list[str]]:
        for instrucao in filter(str.strip, texto.split(";")):  # o `psql` leva varias de uma vez, e o *driver* uma
            self.cursor.execute(instrucao.replace("%", "%%"))
        linhas = [["" if v is None else str(v) for v in x] for x in self.cursor.fetchall()]
        if "q:confirmar" in texto and linhas and linhas[0][0] == "confirma":
            self.por_evento(self.aviso_de_pago())
        return linhas

    def numero(self) -> str:
        self.cursor.execute("SELECT numero_publico FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        return self.cursor.fetchone()[0]

    def no_com(self, rota: str, **corpo):
        codigo, resposta = self.chamar(rota.removeprefix("/internal/"), corpo, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]

    def um(self, texto: str) -> str:
        return next((linha[0] for linha in self.sql(texto)), "")

    def no_no(self, medicao: str) -> dict:
        """O que o guiao encontra no no, com esta medicao por cima das que ela usa."""
        self.cobranca, self.tentativa, self.encomenda = None, 0, None
        ensaio = self

        class Cliente:
            contacto = ensaio.contacto

            def __init__(self) -> None:
                self.escritas: list[str] = []
                clientes.append(self)

            def consentir(self, _texto: str) -> None: ...

            def enviar(self, mensagem: dict) -> None:
                self.escritas.append(ensaio.um("SELECT clock_timestamp()"))
                ensaio.de_outro = self is not clientes[0]
                ensaio.receber(mensagem)

            def exigir_saida(self, _rotulo: str) -> None: ...

        clientes: list[Cliente] = []
        espaco = {
            "json": json, "base64": base64, "time": time, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": self.tenant,
            "TRACO": uuid.uuid4().hex, "Falhou": Falhou, "Cliente": Cliente, "clientes": clientes, "nascidos": [], "sql": self.sql, "um": self.um,
            "kubectl": lambda *_, **__: types.SimpleNamespace(stdout="ligada", returncode=0), "pods_de": lambda _d: ["pod/agr-1"],
            "esperar": self.esperar, "emitir": lambda passo, ok, **_: self.passos.__setitem__(passo, ok),
        }
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + medicao, espaco)  # noqa: S102 - o guiao e nosso
        # A espera do KAM-528 prova-se na base, em `tests_pagamentos.test_limite_do_lote`: aqui eram 35 s por confirmacao.
        espaco.update(no_com=self.no_com, flag_do_pod=lambda _d, nome: DO_POD.get(nome, "ligada"), dar_tempo=lambda _onde: "")
        return espaco

    def medir(self) -> None:
        self.no_no(self.guiao)[self.entrada]()

    def do_numerario(self) -> dict:
        return next(i for i in self.no_com("/internal/store-settings")["itens"] if i["chave"] == "pagamento.numerario_loja")


class TestMedicaoDoPagamento(MedicaoNaBase):
    def test_mede_inteira_numa_loja_so_com_a_conta_manual_e_repoe(self) -> None:
        self.medir()
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertLessEqual({"um so meio", "a pergunta", "em numerario", "mudar de meio", "o meio desligado",
                              "ja paguei", "o ficheiro nao prova", "o botao velho", "a imagem depois de pago", "o dono confirma", "o aviso de pago", "o comprovativo no aviso",
                              "o comprovativo outra vez", "o comprovativo de outra pessoa", "reposicao"}, set(self.passos))
        self.assertEqual((self.do_numerario()["valor"], self.do_numerario()["daLoja"]), (False, False))
        self.cursor.execute("SELECT metodo, estado FROM platform.payment_charges WHERE tenant_id = %s ORDER BY tentativa",
                            (self.tenant,))
        self.assertEqual([tuple(x) for x in self.cursor.fetchall()], [("cod", "cancelada"), ("manual", "paga")])

    def test_sem_o_dono_confirmador_falha_e_repoe_na_mesma(self) -> None:
        self.cursor.execute("DELETE FROM platform.payment_confirmers WHERE tenant_id = %s", (self.tenant,))
        with self.assertRaises(Falhou):
            self.medir()
        self.assertFalse(self.passos["o dono confirma"])
        self.assertEqual((self.do_numerario()["valor"], self.do_numerario()["daLoja"]), (False, False))
