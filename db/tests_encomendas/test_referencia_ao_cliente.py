"""O circuito da referencia e do aviso de paga, com o AGR a correr (KAM-284, criterios 4 e 5).

Os ensaios de unidade do AGR (`services/agr/tests/test_referencia_ao_cliente.py`)
correm o consumidor sobre uma base falsa e com uma leitura do COM fixa. Aqui corre o
mesmo consumidor **montado como o `__main__.py` o monta** — a tranca, o leitor de
conversas, a transaccao do consumo, a DLQ, os entitlements e a resposta do AGR
(`NotificacaoPelaResposta`, a porta do Outbound) — contra o PostgreSQL do gate, e a
leitura do COM e o **SQL dele**, lido do proprio TypeScript:

    platform.evt_emitir  ->  events_outbox.envelope  ->  ConsumidorDeEventos.entregar
        -> SQL_REFERENCIA_DA_ENCOMENDA (kamba_app, RLS do tenant)  ->  EncomendaPeloCom
        -> renderer e camada 2  ->  NotificacaoPelaResposta  ->  platform.agent_replies

**O que nao corre aqui, e fica dito.** A fila e a ponte (`services/worker-canal/src/
ponte.ts`): o envelope entra pela porta que a ponte chama (`entregar`), com o corpo
que ela monta (`corpoDaEntrega`), lido da linha do *outbox* que o publicador
publicaria. E a rota HTTP do COM: o `ComPelaBase` corre o SQL dela e da-lhe a forma
do `comoReferencia`; a rota e a forma medem-se no
`services/com/tests/payments.referencia_ao_cliente.test.ts`, e as chaves no
`TestContratoComOCom` do AGR. As transicoes da encomenda fazem-se pelo caminho da
semente desta suite (`levar_a`, `transitar`), e nao pelo consumidor de pagamentos do
COM, que e Node.

**O oraculo nao se importa do alvo.** O texto esperado escreve-se aqui a partir das
linhas da base (`payment_charges` e `payment_accounts`), com o formato do bloco 1A
aprovado pelo fundador a 2026-12-02. Os numeros sao ficticios (serie 999).
"""

from __future__ import annotations

import asyncio
import datetime
import json
import sys
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import ConsultaDoTypeScript
from tests_encomendas.base import CAUSA_PROVIDER, ComEncomendas
from tests_encomendas.consultas import SQL_LISTAR

_RAIZ = Path(__file__).resolve().parents[2]
for _caminho in (
    _RAIZ / "libs" / "py-core" / "src",
    _RAIZ / "services" / "agr" / "src",
):
    if str(_caminho) not in sys.path:
        sys.path.insert(0, str(_caminho))

from kamba_agr import eventos as evt  # noqa: E402
from kamba_agr import metricas as m  # noqa: E402
from kamba_agr.eventos.consumo import ConsumidorDeEventos, EntregaPorRepetir  # noqa: E402
from kamba_agr.eventos.encomenda import ROTA_DA_REFERENCIA, EncomendaPeloCom  # noqa: E402
from kamba_agr.eventos.pela_resposta import NotificacaoPelaResposta  # noqa: E402
from kamba_agr.registo import carregar  # noqa: E402
from kamba_agr.registo.validar import AmbienteDoRegisto  # noqa: E402
from kamba_agr.tls.especificacoes import ErroDeBackend  # noqa: E402
from kamba_agr.trancas import TrancaDeConversas  # noqa: E402

REFERENCIA_TS = _RAIZ / "services" / "com" / "src" / "payments" / "referencia_ao_cliente.ts"

CONSUMIDOR = "agr_vendedor"
#: O texto do aviso de paga, o que ja existia antes do KAM-284.
TEXTO_DE_PAGA = "O seu pagamento foi confirmado. Vamos preparar o seu pedido."
#: Angola nao tem hora de verao: Luanda e UTC+1 o ano inteiro.
LUANDA = datetime.timezone(datetime.timedelta(hours=1))


def _tabela() -> tuple:
    """Os consumidores dos `registry/*.yaml` reais, como o arranque do AGR os le."""
    from kamba_agr.grafos import para_validar
    from kamba_agr.tls.catalogo import catalogo_do_piloto

    ambiente = AmbienteDoRegisto.do_repositorio(
        _RAIZ, catalogo=catalogo_do_piloto(), construir_grafo=para_validar
    )
    verticais, _, _ = carregar(ambiente, _RAIZ / "registry")
    tabela = evt.consumidores(verticais, ambiente)
    evt.exigir_handlers(tabela)
    return tabela


def _instante(valor) -> str:
    """O `toISOString` do JavaScript: UTC, milissegundos e `Z`."""
    if isinstance(valor, datetime.datetime):
        return valor.astimezone(datetime.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return str(valor)


def _como_comprovativo(linha: dict) -> dict | None:
    """O `comoComprovativo` do COM (KAM-407): so de uma encomenda com cobranca paga."""
    if linha["pago_metodo"] is None:
        return None
    guardadas = linha["lines_snapshot"]
    guardadas = json.loads(guardadas) if isinstance(guardadas, str) else guardadas
    return {
        "linhas": [
            {
                "nome": l["nome"],
                "qty": l["qty"],
                "totalMinor": str(l["preco_minor"] * (1 if l["origem_preco"] == "cotacao_dono" else l["qty"])),
            }
            for l in guardadas
        ],
        "entrega": None if linha["entrega_zona_nome"] is None else {
            "zona": linha["entrega_zona_nome"], "taxaMinor": str(linha["entrega_minor"]),
        },
        "totalMinor": str(linha["total_minor"]),
        "currency": linha["moeda"],
        "metodo": linha["pago_metodo"],
        "pagaAt": _instante(linha["paga_at"]),
    }


def _como_referencia(linha: dict) -> dict:
    """A linha na forma do `comoReferencia` do COM, com o `bigint` em cadeia."""
    cobranca = None
    if linha["charge_id"] is not None:
        cobranca = {
            "chargeId": str(linha["charge_id"]),
            "entidade": None if linha["entidade"] is None else str(linha["entidade"]),
            "referencia": str(linha["referencia"]),
            "valorMinor": str(int(linha["amount_minor"])),
            "currency": str(linha["currency"]),
            "validaAte": _instante(linha["valid_until"]),
        }
    return {
        "orderId": str(linha["order_id"]),
        "estado": str(linha["estado"]),
        "contactId": str(linha["contact_id"]),
        "cobranca": cobranca,
        "numeroPublico": linha["numero_publico"],
        "meioPagamento": linha["meio_pagamento"],
        "pago": None if linha["pago_minor"] is None else {
            "valorMinor": str(linha["pago_minor"]), "currency": linha["moeda"],
        },
        "comprovativo": _como_comprovativo(linha),
        "lidoEm": _instante(linha["lido_em"]),
    }


class ComPelaBase:
    """O `ClienteDoCom` do `EncomendaPeloCom`, sem HTTP e sem Node.

    Corre o `SQL_REFERENCIA_DA_ENCOMENDA` do TypeScript como `kamba_app`, com o
    contexto do tenant do pedido, e toma a **primeira** linha, como o
    `referenciaDaEncomenda` faz. Zero linhas e `NOT_FOUND`.

    Guarda quantas linhas cada leitura deu: o `linhas[0]` do TypeScript esconde
    uma segunda, e qual delas vem primeiro depende do plano da consulta.
    """

    def __init__(self) -> None:
        self.pedidos: list[str] = []
        self.linhas: list[int] = []

    def chamar(self, rota: str, ctx, corpo: dict, tecto_ms: int) -> dict:
        if rota != ROTA_DA_REFERENCIA:
            raise ErroDeBackend("NOT_FOUND", rota)
        self.pedidos.append(corpo["order_id"])
        consulta = ConsultaDoTypeScript("SQL_REFERENCIA_DA_ENCOMENDA", REFERENCIA_TS)
        app = ligacao.ligar("app")
        try:
            cursor = app.cursor()
            factories.contexto(cursor, ctx.tenant_id)
            cursor.execute(consulta.sql, consulta.args(ctx.tenant_id, corpo["order_id"].lower()))
            colunas = [coluna[0] for coluna in cursor.description]
            linhas = [dict(zip(colunas, linha)) for linha in cursor.fetchall()]
            app.rollback()
        finally:
            app.close()
        self.linhas.append(len(linhas))
        if not linhas:
            raise ErroDeBackend("NOT_FOUND")
        return _como_referencia(linhas[0])


class SaidaContada:
    """A porta do Outbound real, com cada envio contado antes de ela escrever."""

    def __init__(self, porta: NotificacaoPelaResposta) -> None:
        self._porta = porta
        self.envios: list[tuple[str, str]] = []

    def notificar(self, *, tenant_id: str, notificacao, chave: str) -> str:
        self.envios.append((chave, notificacao.texto))
        return self._porta.notificar(tenant_id=tenant_id, notificacao=notificacao, chave=chave)


class DonoContado:
    """O aviso ao dono (`PortaDeAvisoAoDono`): aqui conta-se. O envio prova-se na `tests_agr`."""

    def __init__(self) -> None:
        self.por_dar: list[str] = []
        self.avisos: list[str] = []

    def guardar(self, *, consumidor: str, envelope) -> None:
        self.por_dar.append(envelope.tipo)

    def avisar(self, *, bd, tenant_id: str, tentativa: int) -> tuple[str, int]:
        dados, self.por_dar = self.por_dar, []
        self.avisos += dados
        return "dono", len(dados)


def _referencia_mostrada(numero: str) -> str:
    return " ".join(numero[i:i + 3] for i in range(0, len(numero), 3))


def _kwanzas(minor: int) -> str:
    inteiros, centimos = divmod(minor, 100)
    texto = f"{inteiros:,}".replace(",", " ")
    return f"{texto} Kz" if centimos == 0 else f"{texto},{centimos:02d} Kz"


def texto_esperado(entidade: str, referencia: str, valor_minor: int, valida_ate: datetime.datetime) -> str:
    """O bloco 1A, escrito a partir dos valores da base."""
    prazo = valida_ate.astimezone(LUANDA).strftime("%d/%m/%Y às %Hh%M")
    return (
        "Para pagar o seu pedido, use Pagamentos por Referência no Multicaixa Express ou num ATM.\n"
        f"Entidade: {entidade}\n"
        f"Referência: {_referencia_mostrada(referencia)}\n"
        f"Total: {_kwanzas(valor_minor)}\n"
        "Pode pagar até:\n"
        f"{prazo}"
    )


class TestOCircuitoComOAgr(ComEncomendas):
    """Os criterios 4 e 5 do KAM-284, contra o PostgreSQL."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.tabela = _tabela()

    def setUp(self) -> None:
        super().setUp()
        m.METRICAS.repor()
        self.tenant = self.criar_tenant()
        factories.entitlement(self.semente, self.tenant, modulo="vendedor")
        factories.confianca(self.semente, self.tenant)
        # Sem `ativo`, o `SQL_ENTITLEMENT` nega (um tenant nasce `onboarding`) e
        # o consumidor marca o evento `sem_entitlement`. Activar pede os aceites.
        factories.aceitar_contratos_vigentes(self.semente, self.tenant)
        self.semente.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (self.tenant,))
        self.contacto = self.criar_contacto(self.tenant)
        canal = factories.canal(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.conversations "
            "       (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, 'bot', now(), now() + interval '24 hours')",
            (self.tenant, self.contacto, canal),
        )
        self.conta = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, "
            " webhook_token, liquidacao_destino, estado, entidade) VALUES "
            " (%s, 'pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'ativo', '09999')",
            (self.conta, self.tenant),
        )
        # Um prazo por vir e ao minuto: o texto mostra horas e minutos.
        self.prazo = (
            datetime.datetime.now(datetime.UTC).replace(second=0, microsecond=0) + datetime.timedelta(days=1)
        )
        self.com = ComPelaBase()
        self.saida = SaidaContada(NotificacaoPelaResposta(lambda: ligacao.ligar("app")))
        self.dono = DonoContado()
        # Depois do `_limpar` da base, para correr **antes** dele.
        self.addCleanup(self._limpar_o_circuito)

    def _limpar_o_circuito(self) -> None:
        """O que a limpeza da base nao conhece. As encomendas que transitaram ficam."""
        # A lapide de uma fusao prende o contacto que ficou (`contacts_merged_fk`).
        factories.desfazer_fusoes(self.semente, self.tenant)
        factories.apagar_cobrancas(self.semente, self.tenant)
        for tabela in (
            "agent_replies", "events_dlq", "events_consumed", "events_outbox", "events_log",
            "evt_agregado_seq",
            # A semente da confianca: a FK do `trust_level` prende o tenant.
            "trust_level", "kyc_check", "onboarding_case",
        ):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    # ------------------------------------------------------------- o AGR

    def _consumidor(self, *, comprovativo: bool = False) -> ConsumidorDeEventos:
        """O consumidor como o `__main__.py` o monta, com as ligacoes desta base."""

        def app():
            return ligacao.ligar("app")

        def tranca():
            conexao = ligacao.ligar("app")
            conexao.autocommit = True
            return conexao

        encomendas = EncomendaPeloCom(self.com, comprovativo=comprovativo)
        trancas = TrancaDeConversas(tranca)
        # O `__main__.py` fecha-a no encerramento; aqui, no fim de cada ensaio.
        self.addCleanup(lambda: asyncio.run(trancas.fechar()))
        return ConsumidorDeEventos(
            tabela=self.tabela,
            trancas=trancas,
            conversas=evt.LeitorDeConversas(app),
            abrir_ligacao=app,
            fila_de_mortos=evt.FilaDeMortos(app, metricas=m.METRICAS),
            notificador=evt.Notificador(cliente=self.saida, dono=self.dono, metricas=m.METRICAS),
            contactos=encomendas,
            encomendas=encomendas,
            ler_entitlement=evt.LeitorDeEntitlements(app).ler,
            metricas=m.METRICAS,
            comprovativo=comprovativo,
        )

    def _entregar(self, consumidor: ConsumidorDeEventos, envelope: dict, tentativas: int = 1) -> str:
        """O corpo do `corpoDaEntrega` da ponte, e o desfecho do Vendedor."""
        desfecho = asyncio.run(consumidor.entregar({
            "event_id": envelope["id"],
            "tenant_id": self.tenant,
            "envelope": envelope,
            "tentativas": tentativas,
        }))
        return dict(desfecho.por_consumidor).get(CONSUMIDOR, desfecho.desfecho)

    # ------------------------------------------------------------- sementes

    def _encomenda(self, valor: int) -> str:
        linhas = [{"sku": "ensaio-284", "nome": "Ensaio", "qty": 1, "preco_minor": valor,
                   "preco_tipo": "fixo", "origem_preco": "offer_terms"}]
        return self.criar_encomenda(self.tenant, self.contacto, total=valor, linhas=linhas)

    def _cobranca(self, encomenda: str, valor: int, referencia: str, estado: str, tentativa: int) -> str:
        """Nasce `iniciada` (o *trigger* do nascimento) e o dono muda-lhe o estado."""
        self.semente.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, "
            " metodo, amount_minor, valid_until, referencia, tentativa) "
            " VALUES (%s, %s, %s, 'manual', 'manual', %s, %s, %s, %s) RETURNING id::text",
            (self.tenant, encomenda, self.conta, valor, self.prazo, referencia, tentativa),
        )
        cobranca = str(self.semente.fetchone()[0])
        self.semente.execute("UPDATE platform.payment_charges SET estado = %s WHERE id = %s", (estado, cobranca))
        return cobranca

    def _lista_vencidas(self) -> dict[str, bool]:
        """O `SQL_LISTAR` do modulo, como `kamba_app`: a `cobranca_vencida` de cada encomenda."""
        app = ligacao.ligar("app")
        try:
            cursor = app.cursor()
            factories.contexto(cursor, self.tenant)
            cursor.execute(SQL_LISTAR.sql, SQL_LISTAR.args(
                self.tenant, None, self.contacto, None, None, None, None, 20, True))
            colunas = [coluna[0] for coluna in cursor.description]
            lidas = [dict(zip(colunas, linha)) for linha in cursor.fetchall()]
            app.rollback()
        finally:
            app.close()
        return {str(linha["id"]): linha["cobranca_vencida"] for linha in lidas}

    def _emitir(self, tipo: str, encomenda: str, payload: dict) -> dict:
        """O evento pelo `evt_emitir`, e o envelope que o publicador poria na fila."""
        self.semente.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, "
            "p_produtor => 'ensaio-kam-284')",
            (tipo, self.tenant, encomenda, json.dumps({"order_id": encomenda, **payload})),
        )
        evento = str(self.semente.fetchone()[0])
        self.semente.execute("SELECT envelope FROM platform.events_outbox WHERE event_id = %s", (evento,))
        envelope = self.semente.fetchone()[0]
        return json.loads(envelope) if isinstance(envelope, str) else envelope

    def _referencia_emitida(self, encomenda: str, referencia: str, valor: int) -> dict:
        return self._emitir("payment.reference_issued", encomenda, {
            "provider": "proxypay", "referencia": referencia, "valor_minor": valor, "currency": "AOA",
            "expira_at": _instante(self.prazo),
        })

    # ------------------------------------------------------------- leituras

    def _da_base(self, cobranca: str) -> tuple:
        self.semente.execute(
            "SELECT a.entidade, c.referencia, c.amount_minor, c.valid_until "
            "  FROM platform.payment_charges c JOIN platform.payment_accounts a ON a.id = c.account_id "
            " WHERE c.id = %s",
            (cobranca,),
        )
        return tuple(self.semente.fetchone())

    def _respostas(self) -> list[tuple]:
        self.semente.execute(
            "SELECT chave, texto FROM platform.agent_replies WHERE tenant_id = %s ORDER BY criado_at",
            (self.tenant,),
        )
        return [tuple(linha) for linha in self.semente.fetchall()]

    def _contar(self, tabela: str, extra: str = "", parametros: tuple = ()) -> int:
        self.semente.execute(
            f"SELECT count(*) FROM platform.{tabela} WHERE tenant_id = %s {extra}", (self.tenant, *parametros)
        )
        return int(self.semente.fetchone()[0])

    # ------------------------------------------------------------- os ensaios

    def test_os_tres_eventos_repetidos_dao_um_aviso_cada_e_a_dlq_a_zero(self) -> None:
        """Criterio 4: a referencia e a paga uma vez cada; o pagamento so ao dono."""
        valor = 2_450_000
        encomenda = self._encomenda(valor)
        cobranca = self._cobranca(encomenda, valor, "999000123", "emitida", 1)
        consumidor = self._consumidor()

        # A referencia chega ao AGR antes de o COM passar a encomenda a
        # `aguarda_pagamento` (filas independentes): adia, sem marca nem envio.
        referencia = self._referencia_emitida(encomenda, "999000123", valor)
        with self.assertRaises(EntregaPorRepetir) as adiada:
            self._entregar(consumidor, referencia)
        self.assertEqual(adiada.exception.codigo, "adiado")
        self.assertEqual(self.saida.envios, [])
        versao = self.levar_a(self.tenant, encomenda, "aguarda_pagamento")

        # A repeticao da fila: a mesma entrega, e depois a mesma outra vez.
        self.assertEqual(
            [self._entregar(consumidor, referencia, tentativas=t) for t in (2, 3)],
            ["aplicado", "duplicado"],
        )

        # O pagamento: o COM leva a encomenda a `paga` e emite o `order.paid`.
        self.semente.execute(
            "UPDATE platform.payment_charges SET estado = 'paga' WHERE order_id = %s", (encomenda,)
        )
        self.transitar(self.tenant, encomenda, "aguarda_pagamento", "paga", versao, CAUSA_PROVIDER)
        confirmado = self._emitir("payment.confirmed", encomenda, {
            "provider": "proxypay", "referencia": "999000123", "valor_minor": valor, "currency": "AOA",
            "autenticacao": {"authn_method": "hmac", "authn_ok": True},
        })
        paga = self._emitir("order.paid", encomenda, {
            "valor_minor": valor, "currency": "AOA", "paga_via": "provider_autenticado",
        })
        self.assertEqual(
            [self._entregar(consumidor, confirmado) for _ in range(2)], ["aplicado", "duplicado"]
        )
        self.assertEqual([self._entregar(consumidor, paga) for _ in range(2)], ["aplicado", "duplicado"])

        # Dois envios a porta do Outbound, um por aviso, e as duas respostas gravadas.
        self.assertEqual(
            [chave for chave, _ in self.saida.envios],
            [f"{CONSUMIDOR}:{referencia['id']}:notificar_cliente",
             f"{CONSUMIDOR}:{paga['id']}:notificar_cliente"],
        )
        self.assertEqual(
            [texto for _, texto in self._respostas()],
            [texto_esperado(*self._da_base(cobranca)), TEXTO_DE_PAGA],
        )
        # O pagamento avisa o dono, uma vez, e nao o cliente.
        self.assertEqual(self.dono.avisos, ["payment.confirmed"])
        # A DLQ a zero, e uma marca do Vendedor por evento.
        self.assertEqual(self._contar("events_dlq"), 0)
        self.assertEqual(self._contar("events_consumed", "AND consumer = %s", (CONSUMIDOR,)), 3)

    def test_a_paga_leva_o_comprovativo_do_que_a_encomenda_guardou_uma_vez(self) -> None:
        """KAM-407: a cobranca paga e nao a que falhou, a linha cotada pelo total dela, e a taxa a parte."""
        self.semente.execute(
            "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, preco_minor, actor_type, "
            " actor_id) VALUES (%s, 'Talatona', 'Luanda', 'Talatona', 150000, 'owner', 'ensaio') RETURNING id::text",
            (self.tenant,),
        )
        zona = self.semente.fetchone()[0]
        encomenda = self.criar_encomenda(
            self.tenant,
            self.contacto,
            total=1_350_050,
            linhas=[
                {"sku": "ja-apagado", "nome": "Camisa azul", "qty": 2, "preco_minor": 500_000,
                 "preco_tipo": "fixo", "origem_preco": "offer_terms"},
                {"sku": "cotado", "nome": "Lote 40", "qty": 10, "preco_minor": 200_050,
                 "preco_tipo": "sob_consulta", "origem_preco": "cotacao_dono"},
            ],
            entrega_modo="entrega", entrega_zona_id=zona, entrega_zona_nome="Talatona", entrega_minor=150_000,
        )
        self._cobranca(encomenda, 1_350_049, "999000406", "falhada", 1)
        paga = self._cobranca(encomenda, 1_350_050, "999000407", "emitida", 2)
        versao = self.levar_a(self.tenant, encomenda, "aguarda_pagamento")
        self.semente.execute("UPDATE platform.payment_charges SET estado = 'paga' WHERE id = %s", (paga,))
        self.transitar(self.tenant, encomenda, "aguarda_pagamento", "paga", versao, CAUSA_PROVIDER)
        evento = self._emitir("order.paid", encomenda, {
            "valor_minor": 1, "currency": "AOA", "paga_via": "provider_autenticado",
        })
        consumidor = self._consumidor(comprovativo=True)
        self.assertEqual([self._entregar(consumidor, evento) for _ in range(2)], ["aplicado", "duplicado"])

        self.semente.execute(
            "SELECT numero_publico, paga_at FROM platform.orders_mirror WHERE id = %s", (encomenda,)
        )
        numero, paga_at = self.semente.fetchone()
        [(_, texto)] = self._respostas()
        self.assertEqual(
            texto,
            "Recebemos o seu pagamento. O pedido está pago, e vamos prepará-lo.\n\n"
            f"Comprovativo do pedido {numero}\n"
            "- 2 × Camisa azul: 10 000 Kz\n"
            "- 10 × Lote 40: 2 000,50 Kz\n"
            "- Entrega (Talatona): 1 500 Kz\n"
            "Total: 13 500,50 Kz\n"
            "Valor recebido: 13 500,50 Kz\n"
            "Meio de pagamento: Transferência\n"
            f"Confirmado em: {paga_at.astimezone(LUANDA).strftime('%d/%m/%Y às %Hh%M')}\n"
            "Este comprovativo não é factura nem recibo fiscal. Se precisar de factura, escreva «falar com um colega».",
        )
        # O contacto e a encomenda leem-se a parte, e cada leitura da uma linha.
        self.assertEqual(set(self.com.linhas), {1})

    def test_um_contacto_que_se_fundiu_noutro_recebe_o_aviso_na_conversa_de_agora(self) -> None:
        """KAM-482: a encomenda fica com o contacto antigo e a conversa passa para o que ficou."""
        valor = 2_450_000
        encomenda = self._encomenda(valor)
        self._cobranca(encomenda, valor, "999000482", "emitida", 1)
        self.levar_a(self.tenant, encomenda, "aguarda_pagamento")
        ficou = self.criar_contacto(self.tenant)
        self.semente.execute(
            "UPDATE platform.conversations SET contact_id = %s WHERE tenant_id = %s RETURNING id::text",
            (ficou, self.tenant),
        )
        [(conversa,)] = self.semente.fetchall()
        factories.fundir_contacto(self.semente, self.tenant, self.contacto, ficou)
        referencia = self._referencia_emitida(encomenda, "999000482", valor)
        self.assertEqual(self._entregar(self._consumidor(), referencia), "aplicado")
        self.semente.execute(
            "SELECT contact_id::text, conversation_id::text FROM platform.agent_replies WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.assertEqual([tuple(l) for l in self.semente.fetchall()], [(ficou, conversa)])
        # A conversa compara este contacto com o dela antes de repetir os dados para pagar.
        lida = EncomendaPeloCom(self.com).ler(tenant_id=self.tenant, order_id=encomenda, event_id="ensaio")
        self.assertEqual(lida.contact_id, ficou)

    def test_a_listagem_diz_o_prazo_terminado_e_nunca_em_numerario(self) -> None:
        """KAM-471: conta a ultima cobranca, e so com a encomenda por pagar."""
        ontem = self.prazo - datetime.timedelta(days=2)
        casos = {
            "por vencer": ([("manual", self.prazo, "emitida")], True, False),
            "vencida": ([("manual", ontem, "emitida")], True, True),
            "numerario": ([("cod", ontem, "emitida")], True, False),
            "mudou para numerario, com a cobranca por trocar": ([("manual", ontem, "emitida")], True, False),
            "a segunda por vencer": ([("manual", ontem, "expirada"), ("manual", self.prazo, "emitida")], True, False),
            "a segunda vencida": ([("manual", ontem, "expirada"), ("manual", ontem, "emitida")], True, True),
            "sem cobranca": ([], True, False),
            "ainda so registada": ([("manual", ontem, "emitida")], False, False),
        }
        ids = {}
        for n, (nome, (cobrancas, por_pagar, _)) in enumerate(casos.items()):
            ids[nome] = encomenda = self._encomenda(50_000)
            for tentativa, (metodo, prazo, estado) in enumerate(cobrancas, start=1):
                cobranca = self._cobranca(encomenda, 50_000, f"47100{n}{tentativa}", estado, tentativa)
                self.semente.execute(
                    "UPDATE platform.payment_charges SET metodo = %s, valid_until = %s WHERE id = %s",
                    (metodo, prazo, cobranca),
                )
            if nome.startswith("mudou"):
                self.semente.execute(
                    "UPDATE platform.orders_mirror SET meio_pagamento = 'numerario_loja' WHERE id = %s", (encomenda,)
                )
            if por_pagar:
                self.levar_a(self.tenant, encomenda, "aguarda_pagamento")
        lidas = self._lista_vencidas()
        self.assertEqual({nome: lidas[i] for nome, i in ids.items()}, {n: c[2] for n, c in casos.items()})

    def test_o_que_chega_a_porta_e_o_que_esta_na_base(self) -> None:
        """Criterio 5: a entidade, a referencia, o valor e o prazo, contra as linhas da base.

        Duas encomendas no mesmo tenant, cada uma com a sua cobranca emitida, e a
        primeira com uma tentativa anterior `falhada` com outros numeros: o texto de
        cada uma tem de ser o da sua cobranca, e de nenhuma outra.
        """
        primeira, segunda = self._encomenda(2_450_000), self._encomenda(1_000_050)
        # Uma conta antiga do mesmo tenant e do mesmo facilitador, revogada e com
        # outra entidade: o `payment_accounts_um_ativo` so conta as que ocupam, e a
        # leitura tem de tomar a conta **da cobranca**.
        self.semente.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, "
            " webhook_token, liquidacao_destino, estado, entidade) VALUES "
            " ('pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'revogado', '09998')",
            (self.tenant,),
        )
        self._cobranca(primeira, 2_450_001, "999000777", "falhada", 1)
        cobrancas = {
            primeira: self._cobranca(primeira, 2_450_000, "999000123", "emitida", 2),
            segunda: self._cobranca(segunda, 1_000_050, "999000124", "emitida", 1),
        }
        referencias = {primeira: "999000123", segunda: "999000124"}
        consumidor = self._consumidor()
        for encomenda in (primeira, segunda):
            self.levar_a(self.tenant, encomenda, "aguarda_pagamento")
            envelope = self._referencia_emitida(encomenda, referencias[encomenda], 1)
            self.assertEqual(self._entregar(consumidor, envelope), "aplicado")

        # Uma linha por leitura: a `payment_charges_activa_uq` deixa uma so
        # cobranca emitida por encomenda, e a leitura junta-a a encomenda e a sua
        # conta. Com a falhada, a cobranca da outra encomenda ou a conta revogada
        # na juncao, a primeira linha dependia da ordem do plano, e o texto podia
        # ainda bater por acaso.
        self.assertEqual(self.com.linhas, [1, 1])

        enviados = [texto for _, texto in self.saida.envios]
        gravados = [texto for _, texto in self._respostas()]
        esperados = [texto_esperado(*self._da_base(cobrancas[e])) for e in (primeira, segunda)]
        self.assertEqual(enviados, esperados)
        self.assertEqual(gravados, esperados)
        self.assertEqual(self._contar("events_dlq"), 0)

        # A prova de que os numeros vem da base e nao do evento e o `valor_minor`
        # de 1 do *payload*, contra o texto que bate com a base. O controlo abaixo
        # e do oraculo: com o valor trocado na base, o texto esperado muda e o
        # enviado ja nao bate, isto e, o oraculo le mesmo o valor.
        self.semente.execute(
            "UPDATE platform.payment_charges SET amount_minor = amount_minor + 100 WHERE id = %s",
            (cobrancas[primeira],),
        )
        self.assertNotEqual(enviados[0], texto_esperado(*self._da_base(cobrancas[primeira])))
