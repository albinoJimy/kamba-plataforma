"""A `retention_policy`: as classes de retencao como configuracao versionada (KAM-071).

Este ficheiro e a configuracao, e nao ha outra. Nao le base de dados, nao apaga
nada e nao le relogio: diz **que** classe tem **que** prazo, a partir de **que**
instante, por **que** mecanismo, e que tabelas cobre. Quem apaga e o `jobs.py`.

## Todos os prazos sao *proposta*, e isso esta na estrutura e nao num comentario

O `docs/tecnica/08` §11 abre com «os prazos sao **propostas** de engenharia; os
legais estao por confirmar», e o `docs/tecnica/06` §7.4 diz o mesmo no titulo.
Por isso cada `Classe` leva `estado = "proposta"` e o `validar` **recusa** outro
valor: passar um prazo a facto e decisao do parecer juridico, e faz-se mudando
esta constante com a referencia do parecer — nao por esquecimento.

## Quatro conflitos entre fontes, registados aqui

1. **12 contra 13 meses** para `assistant_queries`: o `08` §11 da 12, o `06`
   §7.4 da 12 tambem, e o bloco do KAM-071 manda adoptar **13** (a vida da
   `K_epoca`). Adopta-se 13, pelo bloco, e a divergencia fica na nota da classe.
2. **WORM do SeaweedFS NAO VERIFICADO** (so Clusters): a expiracao de objectos
   e feita por este *job* (`ttl_sto`), e nao por *lifecycle* do servidor.
3. **`audit_log`**: >= prazo fiscal para dinheiro, 12 meses para acessos. Com o
   prazo fiscal nulo, nenhum dos dois e calculavel sem o outro; a classe e
   `conservar` ate o CGT ser confirmado.
4. **Prazo do CGT NAO VERIFICADO** (`E3` §6, D7 com o `08`): o
   `fiscal_retention_years` nao tem valor por omissao, e o *job* recusa purgar
   as classes fiscais sem ele.

E um quinto, de nome: o `06` §7.4 escreve `retencao_fiscal_anos` e o `08` §8.8
`fiscal_retention_years`. Fica o do `08`, que e o do bloco.

## Uma tabela esta numa classe, ou declara que nao guarda dados pessoais

E o criterio 2: o catalogo da base percorre **todas** as tabelas dos esquemas
da aplicacao e exige que cada uma esteja aqui — ou numa `Classe`, ou em
`SEM_DADOS_PESSOAIS` com a razao. E uma lista fechada pela mesma razao do
`INVENTARIO` do *gate* 8: uma lista de fragmentos proibidos nunca fecha, e uma
lista de tabelas declaradas fecha. Quem criar uma tabela responde aqui a
pergunta «que prazo tem isto?».
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

#: A versao desta configuracao. Sobe a cada alteracao de prazo, de mecanismo ou
#: de tabela, e vai em cada linha do `purge_log`: uma purga que nao diz com que
#: politica correu nao se audita.
VERSAO_DA_POLITICA: Final = "2026-12-28.2"

#: O unico estado aceite. Ver a nota do modulo.
ESTADO_PROPOSTA: Final = "proposta"

# ---------------------------------------------------------------- mecanismos

#: `DELETE` por tenant, com o predicado da classe, como `kamba_batch`.
APAGAR: Final = "apagar"
#: `DROP` de particao mensal (sem `UPDATE` nem `DELETE` em massa).
LARGAR_PARTICAO: Final = "largar_particao"
#: O objecto no `StorageProvider` primeiro, a linha depois.
TTL_STO: Final = "ttl_sto"
#: Expira pelo ciclo do repositorio de copias (KAM-079); nao se reescreve.
CICLO_DO_REPOSITORIO: Final = "ciclo_do_repositorio"
#: Vive fora desta base (Loki, Chatwoot); a classe declara o prazo.
EXTERNO: Final = "externo"
#: Corre no processo dono da loja, com o papel que a revisao lhe da.
DELEGADO: Final = "delegado"
#: Fiscal: recusa sem `fiscal_retention_years`.
FISCAL: Final = "fiscal"
#: Nunca se purga automaticamente; a razao vai na classe.
CONSERVAR: Final = "conservar"
#: Dura a relacao com o tenant; sai no encerramento (criterio 9).
ENCERRAMENTO: Final = "encerramento"

MECANISMOS: Final = (
    APAGAR,
    LARGAR_PARTICAO,
    TTL_STO,
    CICLO_DO_REPOSITORIO,
    EXTERNO,
    DELEGADO,
    FISCAL,
    CONSERVAR,
    ENCERRAMENTO,
)

#: Os mecanismos que o `jobs.py` executa nesta base.
MECANISMOS_EXECUTADOS: Final = (APAGAR, LARGAR_PARTICAO, TTL_STO, FISCAL)

#: A variavel de ambiente do prazo fiscal. **Sem omissao**: ver a nota do modulo.
VARIAVEL_FISCAL: Final = "KAMBA_FISCAL_RETENTION_YEARS"

#: O tecto do alargamento por PME da classe `conversas` (`08` §11).
CONVERSAS_MAXIMO_DIAS: Final = 365


class PoliticaInvalida(ValueError):
    """A configuracao contradiz uma regra que a torna segura."""


@dataclass(frozen=True)
class Prazo:
    """Um prazo, numa so unidade. Os meses contam-se pelo calendario."""

    horas: int = 0
    dias: int = 0
    meses: int = 0

    def __post_init__(self) -> None:
        unidades = [v for v in (self.horas, self.dias, self.meses) if v]
        if len(unidades) != 1 or unidades[0] < 0:
            raise PoliticaInvalida("um prazo tem exactamente uma unidade, positiva")

    def antes_de(self, instante: datetime) -> datetime:
        """O instante `instante - prazo`. E o limite: o que e anterior sai."""
        if instante.tzinfo is None:
            raise PoliticaInvalida("um instante sem fuso nao e um instante")
        if self.horas:
            return instante - timedelta(hours=self.horas)
        if self.dias:
            return instante - timedelta(days=self.dias)
        return recuar_meses(instante, self.meses)


def recuar_meses(instante: datetime, meses: int) -> datetime:
    """`instante` menos `meses` de calendario, com o dia limitado ao do mes.

    31 de Marco menos um mes e 28 (ou 29) de Fevereiro, e nao 3 de Marco: um
    prazo de meses que transborda para o mes seguinte apagava dados com dias de
    antecedencia.
    """
    total = instante.year * 12 + (instante.month - 1) - meses
    ano, mes = divmod(total, 12)
    mes += 1
    dia = min(instante.day, _dias_do_mes(ano, mes))
    return instante.replace(year=ano, month=mes, day=dia)


def _dias_do_mes(ano: int, mes: int) -> int:
    seguinte = datetime(ano + (mes == 12), mes % 12 + 1, 1)
    return (seguinte - timedelta(days=1)).day


@dataclass(frozen=True)
class Tabela:
    """Uma tabela coberta por uma classe.

    `ligada` diz se o `jobs.py` tem o caminho que a purga. Uma tabela por ligar
    esta **mapeada** (o criterio 2 conta-a) e o *job* regista-a como `recusada`
    com `sem_caminho` — nunca como `ok`. A `pendencia` diz porque e quem paga.
    """

    nome: str
    ligada: bool = False
    pendencia: str = ""


@dataclass(frozen=True)
class Classe:
    """Uma classe de retencao. Ver a nota do modulo."""

    nome: str
    mecanismo: str
    inicio: str
    tabelas: tuple[Tabela, ...] = ()
    prazo: Prazo | None = None
    maximo: Prazo | None = None
    fiscal: bool = False
    estado: str = ESTADO_PROPOSTA
    fonte: str = ""
    nota: str = ""


def _t(nome: str, ligada: bool = False, pendencia: str = "") -> Tabela:
    return Tabela(nome, ligada, pendencia)


_RELACAO = (
    "dura a relacao com o tenant e sai no encerramento pela purga do off-boarding "
    "(kamba_core.offboarding.purga, KAM-098); a que la nao tem caminho fica recusada"
)
_FISCAL_IMUTAVEL = (
    "registo imutavel por trigger (deny_mutation); com o prazo fiscal definido "
    "a purga e listada em dry-run e recusada em efectiva ate haver caminho de "
    "escrita (decisao do fundador, D7)"
)

#: As classes. A ordem e a de execucao.
POLITICA: Final[tuple[Classe, ...]] = (
    Classe(
        "conversas",
        APAGAR,
        "fecho da janela de 24 h de cada mensagem; o registo de envio, sem texto, pelo da conversa",
        (
            _t("platform.outbound_messages", ligada=True),
            _t("platform.handoffs", ligada=True),
            _t("platform.tool_audit", ligada=True),
            _t("platform.draft_decisions", ligada=True),
            _t("platform.agent_replies", ligada=True),
            # KAM-223: o texto do cliente, e o do dono pelo painel.
            _t("platform.agent_messages", ligada=True),
            _t("platform.tool_idempotency", ligada=True),
            _t("platform.inbound_events", ligada=True),
        ),
        prazo=Prazo(dias=90),
        maximo=Prazo(dias=CONVERSAS_MAXIMO_DIAS),
        fonte="docs/tecnica/08 §11",
        nota="a PME pode alargar ate 12 meses com justificacao registada",
    ),
    Classe(
        "audio",
        TTL_STO,
        "media_assets.retain_until (criacao + 24 h, KAM-020)",
        (_t("platform.media_assets", ligada=True),),
        prazo=Prazo(horas=24),
        maximo=Prazo(horas=72),
        fonte="docs/tecnica/08 §7.5 e §11",
        nota=(
            "o retain_until conta da criacao e nao da transcricao (0012), pelo "
            "que e mais curto do que os dois prazos do criterio; as imagens e os "
            "documentos expiram pelo mesmo retain_until"
        ),
    ),
    Classe(
        "assistant_queries",
        LARGAR_PARTICAO,
        "mes da particao",
        prazo=Prazo(meses=13),
        fonte="docs/tecnica/06 §7.4; bloco do KAM-071",
        nota="13 e nao os 12 do 08 §11: a vida da K_epoca (conflito 1)",
    ),
    Classe(
        "assistant_query_texto",
        LARGAR_PARTICAO,
        "mes da particao",
        prazo=Prazo(dias=90),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "logs_tecnicos",
        EXTERNO,
        "instante do registo",
        prazo=Prazo(dias=30),
        fonte="docs/tecnica/08 §11",
        nota="Loki e traces: rotacao do proprio armazenamento (KAM-080)",
    ),
    Classe(
        "events_outbox",
        APAGAR,
        "events_outbox.publicado_at",
        (
            _t("platform.events_outbox", ligada=True),
        ),
        prazo=Prazo(dias=7),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "events_log",
        LARGAR_PARTICAO,
        "mes da particao (ocorrido_em)",
        (
            _t("platform.events_log", ligada=True),
            _t(
                "platform.events_log_default",
                pendencia=(
                    "a particao DEFAULT nao se larga: tem as linhas sem mes "
                    "proprio; o job cria as mensais (M..M+2) para que deixe de "
                    "as receber"
                ),
            ),
        ),
        prazo=Prazo(meses=24),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "events_consumed",
        APAGAR,
        "events_consumed.processado_at",
        (
            _t("platform.events_consumed", ligada=True),
            _t(
                "platform.evt_acoes",
                pendencia="idempotencia de accoes externas; prazo por fixar (KAM-080)",
            ),
        ),
        prazo=Prazo(dias=90),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "events_dlq",
        APAGAR,
        "events_dlq.resolvido_at (entradas abertas nunca saem)",
        (
            _t("platform.events_dlq", ligada=True),
            _t("platform.evt_dlq_aprovacoes", ligada=True),
        ),
        prazo=Prazo(dias=30),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "entrada_em_quarentena",
        APAGAR,
        "unrouted_events.recebido_at",
        (_t("platform.unrouted_events", ligada=True),),
        prazo=Prazo(dias=7),
        fonte="docs/gwy.md (quarentena de 7 dias, KAM-018)",
    ),
    Classe(
        "llm_call_log",
        LARGAR_PARTICAO,
        "mes da particao (ts)",
        (
            _t("dat.llm_call_log", ligada=True),
            _t(
                "dat.llm_call_log_default",
                pendencia="a particao DEFAULT nao se larga (ver events_log)",
            ),
        ),
        prazo=Prazo(meses=13),
        fonte="docs/tecnica/06 §7.4",
    ),
    Classe(
        "contadores_do_registo",
        APAGAR,
        "onboarding_contador.actualizado_at",
        # KAM-236 (revisao da inscricao na base). As janelas do anti-abuso e do
        # OTP do registo, por chave HMAC ou opaca, sem tenant. A maior janela
        # perguntada e de 24 h. Apaga-as o executor, como lote, pela forma da
        # quarentena da entrada: o `kamba_app` nao apaga linhas (dicionario §2).
        (_t("platform.onboarding_contador", ligada=True),),
        prazo=Prazo(horas=25),
        fonte="packages/core-ts/src/inscricao/sql.ts (PARADA_MS)",
    ),
    Classe(
        "idempotencia_do_painel",
        APAGAR,
        "painel_idempotencia.criado_at",
        # KAM-240 (revisao da idempotencia do painel). A chave do PATCH dos
        # produtos, a impressao do pedido e a resposta do COM, por tenant e sem
        # pessoa. A chave vale 24 h; apaga-a o executor, como lote, uma hora
        # depois. Decisao da coordenacao do lote 19 (2026-11-22), que o fundador
        # pode reabrir: o `kamba_app` nao apaga linhas (dicionario §2).
        (_t("platform.painel_idempotencia", ligada=True),),
        prazo=Prazo(horas=25),
        fonte="services/onboarding-web/src/painel/idempotencia.ts (VALIDADE_DA_CHAVE_MS)",
    ),
    Classe(
        "moradas_de_entrega",
        APAGAR,
        "delivery_addresses.expira_at (o prazo do KAM-395, posto pelo COM)",
        # KAM-395: a morada cifrada, com o bairro, a referencia e o pin. O prazo ja vem
        # na linha: curto na que nunca deu encomenda, o da entrega na usada. O *job* so
        # soma uma hora, para nao correr contra quem ainda a esta a usar.
        (_t("platform.delivery_addresses", ligada=True),),
        prazo=Prazo(horas=1),
        fonte="docs/tecnica/07 §14.3; packages/core-ts/src/identity/moradas.ts",
        nota="proposta, a confirmar por parecer (KAM-104)",
    ),
    Classe(
        "lg_checkpoints",
        DELEGADO,
        "ultima escrita da thread",
        (
            _t("lg.checkpoints", pendencia="kamba_agr.retencao.varrer (KAM-026)"),
            _t("lg.checkpoint_writes", pendencia="kamba_agr.retencao.varrer (KAM-026)"),
        ),
        prazo=Prazo(dias=30),
        fonte="docs/tecnica/02 §12; services/agr/src/kamba_agr/retencao.py",
        nota="o 90 dias apos fecho do 08 §11 e outro relogio; o AGR fica com o seu",
    ),
    Classe(
        "chatwoot",
        EXTERNO,
        "fecho da janela de 24 h da ultima mensagem da conversa",
        prazo=Prazo(dias=90),
        fonte="docs/tecnica/08 §11",
        nota="apaga-as o onboarding-lote pela API do Chatwoot (lote/conversas.ts, KAM-564), desligado por omissao",
    ),
    Classe(
        "backup_wal",
        CICLO_DO_REPOSITORIO,
        "arquivo do segmento",
        prazo=Prazo(dias=7),
        fonte="docs/tecnica/08 §11; infra/backup/cobertura.yaml (pitr_dias)",
        nota="sem reescrita; o erasure ledger e reaplicado no restauro (KAM-070/085)",
    ),
    Classe(
        "backup_diario",
        CICLO_DO_REPOSITORIO,
        "instante da copia",
        prazo=Prazo(dias=35),
        fonte="docs/tecnica/08 §11; infra/backup/cobertura.yaml (retencao_dias)",
        nota="sem reescrita; o erasure ledger e reaplicado no restauro (KAM-070/085)",
    ),
    Classe(
        "fiscal_encomendas",
        FISCAL,
        "criacao da encomenda",
        (
            _t("platform.orders_mirror", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_state_log", pendencia=_FISCAL_IMUTAVEL),
            # KAM-406: a preparacao, os passos dela e o que faltou, com o valor. Seguem a encomenda.
            _t("platform.order_preparations", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_preparation_log", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_missing_items", pendencia=_FISCAL_IMUTAVEL),
            # KAM-399: o pedido do cliente para cancelar uma paga, e a decisao da loja.
            _t("platform.order_cancel_requests", pendencia=_FISCAL_IMUTAVEL),
            # KAM-411: o que a loja quis mudar numa encomenda, com linhas e valores.
            _t("platform.order_corrections", pendencia=_FISCAL_IMUTAVEL),
            # KAM-408: a saida e a entrega, e cada passo delas.
            _t("platform.order_deliveries", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_delivery_log", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_intents", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.order_reconciliation_issues", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.stock_reservations", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.price_quotes", pendencia=_FISCAL_IMUTAVEL),
        ),
        fiscal=True,
        fonte="docs/tecnica/08 §8.8 e §11; E3 §6",
    ),
    Classe(
        "fiscal_pagamentos",
        FISCAL,
        "ocorrido_at do evento",
        (
            _t("platform.payment_events", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.payment_charges", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.payment_callbacks_inbox", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.manual_confirmations", pendencia=_FISCAL_IMUTAVEL),
            # KAM-433: o que a operacao decidiu de uma confirmacao retida.
            _t("platform.retained_payment_reviews", pendencia=_FISCAL_IMUTAVEL),
            # KAM-495: de quando a quando a KAMBA parou as confirmacoes, quem e porque.
            _t("platform.payment_confirmation_suspensions", pendencia=_FISCAL_IMUTAVEL),
            # KAM-533: o ultimo elo provado de cada cobranca, e o que a verificacao encontrou e quem o viu.
            _t("platform.payment_ledger_proofs", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.payment_anomalies", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.refund_cases", pendencia=_FISCAL_IMUTAVEL),
            # KAM-404: o que o dono decidiu de cada caso, e o que o banco disse. O registo
            # de dinheiro que saiu ou entrou fora da plataforma sai com o do pagamento.
            _t("platform.refund_decisions", pendencia=_FISCAL_IMUTAVEL),
            _t("platform.bank_entries", pendencia=_FISCAL_IMUTAVEL),
            # KAM-059: a aprovacao de ops da confirmacao de um ciclo. E a prova
            # humana de um pagamento, como a `manual_confirmations`, e o
            # `actor_id` e de staff — sai com o prazo fiscal do pagamento.
            _t("platform.billing_ops_approvals", pendencia=_FISCAL_IMUTAVEL),
        ),
        fiscal=True,
        fonte="docs/tecnica/08 §8.8 e §11; E3 §6",
    ),
    Classe(
        "fiscal_facturas",
        FISCAL,
        "emissao da factura",
        fiscal=True,
        fonte="docs/tecnica/08 §8.8 (fiscal_docs)",
        nota="a tabela fiscal_docs ainda nao existe; a classe fica declarada",
    ),
    Classe(
        "registo_de_conformidade",
        CONSERVAR,
        "nao se aplica",
        (
            _t("platform.audit_log", pendencia="append-only; >= prazo fiscal (conflito 3)"),
            _t("platform.audit_heads", pendencia="cabeca da cadeia do audit_log"),
            _t(
                "platform.erasure_ledger",
                pendencia=(
                    "e o que impede um restauro de ressuscitar titulares "
                    "apagados; nunca sai antes da copia mais antiga"
                ),
            ),
            _t("platform.dsar_requests", pendencia="prova do pedido do titular"),
            _t("platform.purge_log", pendencia="prova da purga"),
            _t("platform.consent_event", pendencia="relacao + prescricao (a confirmar)"),
            _t("platform.contract_acceptance", pendencia="prova contratual da PME"),
            # KAM-088 (0044). *Append-only* por *trigger*: a decisao e o que
            # justifica um produto publicado ou recusado, e o recurso e
            # uma linha nova.
            _t("platform.screening_decision", pendencia="prova da decisao de screening"),
            # KAM-089 (0048). A decisao humana e o caso que ela decidiu: o
            # registo e *append-only* por *trigger*, e o caso e o que da sentido
            # as linhas dele. A `nota_enc` do revisor pode levar dados
            # pessoais e vai cifrada; o prazo e o da prova, por decidir.
            _t("platform.review_case", pendencia="prova da revisao humana"),
            _t("platform.review_decision_log", pendencia="prova da revisao humana"),
            # KAM-677. Duas pessoas da KAMBA disseram que a loja existia, e isso deixou-a receber mais: fica com a prova, e nenhum
            # papel a apaga. A morada pode ser a casa do dono, e o prazo fica por decidir.
            _t("platform.store_visit", pendencia="prova da visita a loja"),
            # KAM-092 (revisao dos eventos do tenant). O registo de estados e
            # *append-only* por *trigger*: e o que diz quando e porque um tenant
            # foi activado, restringido, suspenso ou encerrado. O prazo e o da
            # prova, por decidir.
            _t("platform.tenant_state_log", pendencia="prova das transicoes do tenant"),
            # KAM-097 (revisao de T&S). Os sinais e a escada de sancoes: o
            # registo *append-only* do que levou a cada passo e do recurso. Sem
            # dados pessoais (so referencias); o prazo e o da prova de uma
            # decisao recorrivel, por decidir.
            _t("platform.ts_signal", pendencia="prova de uma sancao recorrivel"),
            _t("platform.ts_sanction", pendencia="prova de uma sancao recorrivel"),
        ),
        fonte="docs/tecnica/08 §11",
    ),
    Classe(
        "relacao",
        ENCERRAMENTO,
        "encerramento do tenant",
        (
            _t("platform.tenants", pendencia=_RELACAO),
            _t("platform.tenant_channels", pendencia=_RELACAO),
            _t("platform.contacts", pendencia=_RELACAO),
            _t("platform.contact_endpoints", pendencia=_RELACAO + "; expira_at com KAM-072"),
            # KAM-208 (revisao `0087`). O pseudonimo do telefone sem tenant: sai
            # com o contacto (o *trigger* `contacts_xtenant_esquecer`) e vence
            # aos 90 dias do `visto_at` pela purga do lote de T&S (D4), menos o
            # do dono enquanto for dono (D4b). Nao e este *job* que o apaga.
            _t(
                "platform.contact_xtenant_pseudonym",
                pendencia=_RELACAO + "; visto_at aos 90 dias pela purga do lote de T&S (KAM-208)",
            ),
            _t("platform.contact_deks", pendencia=_RELACAO),
            # KAM-394 (revisao dos dados do cliente). O nome, o segundo contacto, o
            # NIF, o email e as observacoes, cifrados com a DEK do contacto: saem com ele.
            _t("platform.contact_details", pendencia=_RELACAO),
            _t("platform.conversations", pendencia=_RELACAO),
            _t("platform.owner_contacts", pendencia=_RELACAO),
            _t("platform.owner_notices", pendencia=_RELACAO),
            # KAM-118 (revisao do canal do dono). As fichas das accoes
            # sensiveis a espera do botao: vivem com o contacto dono, que elas
            # apontam por FK composta, e saem no encerramento. Uma ficha tem
            # 15 min de vida (*proposta*), mas a linha fecha-se pelo `estado` e
            # nao se apaga: e a prova de que a confirmacao foi pedida e por quem.
            _t("platform.owner_actions", pendencia=_RELACAO),
            # KAM-223 (revisao do canal do dono pelo painel). As trocas de
            # telefone do dono: o HMAC dos numeros, nunca o numero, e o estado.
            # Vivem com o contacto dono, que apontam por FK composta, e uma
            # troca decidida nao se apaga: e a prova de quem pediu, por que
            # numero e como acabou. Saem no encerramento.
            _t("platform.owner_phone_changes", pendencia=_RELACAO),
            # KAM-556 (revisao do dono sem o telemovel). Os pedidos para devolver a
            # loja ao dono: quem da KAMBA confirmou quem ele e, e o SHA-256 das duas
            # metades do codigo. Sem telefone. Saem no encerramento, como as trocas.
            _t("platform.owner_recovery", pendencia=_RELACAO),
            # KAM-123 (revisao do Orcamento expresso). Os pedidos de
            # orcamento: conversa comercial do tenant com o cliente, sem
            # numeracao fiscal (nao e factura). Vivem com a relacao e saem no
            # encerramento.
            _t("platform.quote_requests", pendencia=_RELACAO),
            # KAM-412 (revisao dos indicadores de vendas). As contas de vendas da
            # loja e o que nela se procurou: numeros, palavras do catalogo dela e
            # `sku`, sem contacto, conversa nem turno. Saem no encerramento; os 36
            # meses do 06 §9.3 cumpre-os antes o *job* `indicadores`.
            _t("dat.agg_tenant_dia", pendencia=_RELACAO),
            _t("dat.procura_dia", pendencia=_RELACAO),
            # KAM-121 (revisao do social do dono). O perfil de marca, o
            # calendario semanal e os itens dele: o que a loja diz de si e o
            # que o modulo `social` lhe propoe publicar. Nenhuma coluna de
            # pessoa; os factos sao do dono, sobre a loja. Vivem com a
            # relacao e saem no encerramento.
            _t("platform.brand_profile", pendencia=_RELACAO),
            _t("platform.content_calendar", pendencia=_RELACAO),
            _t("platform.content_items", pendencia=_RELACAO),
            _t("platform.handoff_accounts", pendencia=_RELACAO),
            _t("platform.channel_onboarding", pendencia=_RELACAO),
            _t("platform.channel_coexistence", pendencia=_RELACAO),
            _t("platform.payment_accounts", pendencia=_RELACAO),
            _t("platform.payment_confirmers", pendencia=_RELACAO),
            # KAM-433 (revisao da segunda pessoa). Quem escreveu o codigo e quando passou a contar.
            _t("platform.payment_confirmer_requests", pendencia=_RELACAO),
            # KAM-402. Para que conta mudou o dinheiro da loja, quando e por que contacto.
            _t("platform.payment_account_changes", pendencia=_RELACAO),
            _t("platform.fraud_signals", pendencia=_RELACAO),
            _t("platform.provisioning_step", pendencia=_RELACAO),
            # KAM-087 (0043). O caso vive com o tenant pre-alocado. Os
            # documentos K1 de um caso rejeitado, abandonado ou cancelado esquecem-se a
            # D+30 do `fase_at` pelo `ServicoKyc.purgar` (TypeScript), que
            # nenhum agendador chama ainda; os de um caso vivo seguem a relacao.
            _t("platform.onboarding_case", pendencia=_RELACAO),
            # KAM-092. Os gates de activacao vivem com o caso, e saem com ele.
            _t("platform.onboarding_gate", pendencia=_RELACAO),
            # KAM-236 (revisao da inscricao na base). O desafio do OTP de um
            # caso: so o HMAC do codigo, um por caso, marcado usado no acerto e
            # no esgotamento (nunca apagado pela aplicacao).
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): sai pela purga.
            _t("platform.onboarding_otp", pendencia=_RELACAO),
            # KAM-239 (revisao do guia na base). O estado do guia do ES de um
            # caso: um por caso, os identificadores da Meta do numero ligado e
            # nunca o numero; nao se apaga pela aplicacao.
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): sai pela purga.
            _t("platform.onboarding_guia", pendencia=_RELACAO),
            # KAM-531 (revisao dos documentos da loja). O aviso por dar ao dono, so com
            # codigos, e a chave de uma vez com que uma pessoa da KAMBA abre um documento,
            # so com o SHA-256 dela. Saem pela purga, como o OTP e o guia.
            _t("platform.onboarding_aviso", pendencia=_RELACAO),
            _t("platform.kyc_acesso", pendencia=_RELACAO),
            # KAM-248 (decisao do fundador de 2026-12-09, P4 = A). As sessoes do
            # painel revogadas (KAM-236): um identificador aleatorio ou um corte
            # e instantes, do tenant. Passaram de `SEM_DADOS_PESSOAIS` para esta
            # classe porque a purga do encerramento as apaga, e so apaga a
            # `relacao`.
            _t("platform.painel_revogacao", pendencia=_RELACAO),
            # KAM-248 (revisao das provas do encerramento). Os desafios do OTP e
            # da ligacao ao e-mail do titular: so o HMAC, um por prova e por
            # tenant, marcados usados (nunca apagados pela aplicacao). Vivem com
            # o pedido de encerramento e saem pela purga dele, no D30.
            _t("platform.offboarding_prova", pendencia=_RELACAO),
            # KAM-425 (revisao das definicoes da loja). O que a loja escolheu e
            # quem o mudou, so de acrescentar. Nenhum dado de cliente: o `valor`
            # e um booleano, um inteiro ou um codigo.
            _t("platform.tenant_settings", pendencia=_RELACAO),
            # KAM-397. O endereco e o contacto que a loja publica podem ser os de quem vende em
            # nome individual (a confirmar por parecer). As encomendas apontam para a linha: o
            # encerramento limpa-a em vez de a apagar.
            _t("platform.pickup_points", pendencia=_RELACAO + "; a linha fica, sem endereco nem contacto"),
            # KAM-094 (revisao do catalogo minimo). As tentativas do teste
            # ponta a ponta vivem com o caso, que as aponta por FK composta, e
            # saem com ele. Nenhuma coluna de pessoa: o telefone de onde o dono
            # mandou o «teste» e o texto da resposta nao se guardam.
            _t("platform.onboarding_smoke", pendencia=_RELACAO + "; sai com o caso de onboarding"),
            _t(
                "platform.kyc_check",
                pendencia=_RELACAO + "; casos mortos: D+30 pelo ServicoKyc.purgar, sem agendador",
            ),
            # KAM-049 (revisao do Catalogo AI). A ingestao de uma foto e o que
            # a visao leu dela: vive com o catalogo do tenant e sai no
            # encerramento. A foto em si esta no STO, presa ao tenant pela
            # `media_ref`, e expira pelo `retain_until` do objecto.
            _t(
                "platform.catalog_ingestions",
                pendencia=_RELACAO + "; a foto no STO expira pelo retain_until (90 dias, proposta)",
            ),
            # KAM-390 (revisao do stock do dono). As importacoes por CSV: o
            # ficheiro limpa-se quando acaba, e fica o relatorio (linha, `sku` e
            # motivo). Vive com o catalogo do tenant e sai no encerramento.
            _t("platform.catalog_imports", pendencia=_RELACAO),
            # KAM-120 (revisao da Foto de produtos). O trabalho de melhoramento
            # de uma foto: vive com o catalogo do tenant e sai no
            # encerramento. O original e a versao estao no STO, presos ao
            # tenant pela `origem_ref` e pela `versao_ref`, e expiram pelo
            # `retain_until` do objecto.
            _t(
                "platform.image_jobs",
                pendencia=_RELACAO + "; o original e a versao no STO expiram pelo retain_until",
            ),
            # KAM-095 (revisao da lista de espera). A entrada de um caso na
            # fila do limite de onboarding: vive com o caso, que a aponta por
            # FK composta e nao sai antes dela. Nenhuma coluna de pessoa; o
            # convite esta em hash.
            _t("platform.waitlist_entry", pendencia=_RELACAO + "; sai com o caso de onboarding"),
            _t("servicos.bookings", pendencia=_RELACAO),
            # KAM-438 (revisao da fila de lembretes). Vive com a marcacao que lembra
            # e sai no encerramento. Sem texto e sem telefone.
            _t("platform.reminders", pendencia=_RELACAO),
            # KAM-393 (revisao dos carrinhos guardados). Os fechados ficam para as
            # contagens (KAM-411 e KAM-412). Sem texto e sem telefone.
            _t("platform.saved_carts", pendencia=_RELACAO),
            # KAM-475 (revisao dos avisos guardados). Vivem com o pedido de que avisam.
            # Sem texto e sem telefone.
            _t("platform.held_notices", pendencia=_RELACAO),
        ),
        fonte="docs/tecnica/08 §7.1 e §11 (PME: relacao + fiscal)",
    ),
)

#: As tabelas que nao guardam dados pessoais, com a razao. Ver a nota do modulo.
SEM_DADOS_PESSOAIS: Final[Mapping[str, str]] = {
    "platform.entitlements": "limites do plano",
    "platform.evt_subscricoes": "configuracao de consumidores",
    "platform.cofre_sem_dono": "nomes de segredos com sufixo aleatorio, sem valor e sem tenant (KAM-514)",
    "platform.evt_agregado_seq": "contador por agregado",
    "platform.hmac_key_versions": "versoes de chave, sem chave",
    "platform.order_state_graph": "grafo de estados, sem tenant",
    "platform.payment_checks": "a hora das duas verificacoes dos pagamentos, sem tenant (KAM-533)",
    "platform.payment_outbox_map": "mapa de tipos de evento, sem tenant",
    "platform.consent_texts": "texto do consentimento, igual para todos",
    "platform.contract_document": "texto do contrato, igual para todos; quem o publicou e o codigo de uma pessoa da KAMBA (KAM-546)",
    "platform.gestao_assinaturas": "o que cada pessoa da KAMBA assinou na pagina dos gestores; e prova e nao se apaga, como a audit_log (KAM-654)",
    "platform.gestao_entradas": "quem entrou na pagina dos gestores, pelo codigo; apaga-se aos 90 dias, e a prova e do audit_log (KAM-652)",
    "platform.gestao_leituras": "o que a pagina dos gestores abriu para ler; a propria funcao apaga aos 90 dias, e a prova e do audit_log (KAM-651)",
    "platform.contract_proposal": "o texto do contrato que a versao instalada traz, por publicar (KAM-546)",
    "platform.message_templates": "modelos de mensagem do negocio",
    "platform.tenant_usage": "contadores de uso",
    "platform.usage_ledger": "contadores de uso",
    "platform.channel_quality_log": "qualidade do numero do negocio",
    "platform.tenant_destinations": "destinos de transferencia do negocio",
    "platform.destination_authorization": "o documento da APD para um fornecedor, sem dados de loja; quem o registou e o codigo de uma pessoa da KAMBA (KAM-558)",
    "platform.offer_terms": "catalogo: vida do catalogo",
    # KAM-396: as zonas da loja e o preco de cada uma. As encomendas apontam-lhes.
    "platform.delivery_zones": "catalogo: as zonas de entrega da loja e o preco delas",
    # KAM-391: os armazens e as lojas, e quanto ha em cada um. As reservas apontam-lhes.
    "platform.stock_points": "catalogo: os sitios onde a loja tem stock",
    "platform.stock_levels": "catalogo: quanto ha de cada artigo em cada sitio",
    # KAM-059: o billing da plataforma. Nenhuma das quatro guarda dado de
    # pessoa: o preco de um plano, a assinatura e os ciclos de uma loja, e a
    # sombra da comissao (identificadores e valores).
    "platform.price_book": "precario da assinatura, igual para todos",
    "platform.subscriptions": "assinatura do negocio a KAMBA",
    "platform.billing_cycles": "ciclos de facturacao do negocio",
    # KAM-534: a mensalidade. Quem decide e o codigo de uma pessoa da KAMBA, e o motivo recusa telefones e IBAN.
    "platform.subscription_items": "o que a loja paga a KAMBA por cima da base",
    "platform.billing_payment_claims": "o dono diz que transferiu um mes: o numero da operacao, que recusa IBAN",
    "platform.billing_cycle_items": "as parcelas de um mes da assinatura do negocio",
    "platform.billing_account_changes": "a conta da KAMBA, e quem a propos e confirmou",
    "platform.billing_checks": "a hora de cada tarefa da mensalidade, sem tenant",
    "platform.commission_accruals": "sombra da comissao: identificadores e valores",
    # KAM-058: os passos da regua de cobranca. Um ciclo, um passo, um resultado
    # e um instante; o texto da mensagem nao se guarda.
    "platform.billing_dunning_steps": "passos da regua de cobranca do negocio",
    # KAM-124: o custo por modulo de entrada. O ledger guarda o tenant, o
    # modulo, quanto custou e a referencia opaca da origem — nunca o contacto
    # nem o conteudo —, e e so de acrescentar (nem o dono o apaga). Os precos
    # de teste sao de plataforma.
    "platform.module_cost_ledger": "custo do negocio por modulo: identificadores e valores",
    "platform.module_test_prices": "precos de teste dos modulos, iguais para todos",
    # KAM-095: o limite de clientes novos por 7 dias, uma linha da plataforma.
    "platform.onboarding_capacity": "limite de onboarding da plataforma, sem tenant",
    # KAM-236: as sessoes do painel revogadas estavam aqui; desde o KAM-248 estao
    # na classe `relacao`, que e a que a purga do encerramento apaga.
    # KAM-096: o nivel de confianca e o tecto por pedido, uma linha por tenant.
    # O historico das alteracoes vive no `audit_log` (`trust.tecto`).
    "platform.trust_level": "nivel e tecto por pedido do tenant: um limite, sem pessoa",
    # KAM-098: as fases do encerramento de um tenant. Sao a prova do
    # encerramento e da purga, e o certificado le-se delas; contagens e resumos.
    "platform.offboarding_run": "fases do encerramento: estado, prazo e resumos, sem pessoa",
    # KAM-117: os episodios de churn e de dormente. Um tenant, um sinal de
    # dominio fechado e instantes; recalculaveis pelo *job* a qualquer altura.
    "platform.churn_signal_episode": "sinais de churn do negocio: um sinal e instantes",
    # KAM-127: o experimento dos modulos de entrada. A decisao de cada modulo e
    # global (sem tenant) e a exclusao e um tenant e um motivo de dominio
    # fechado; nenhuma leva titular nem conteudo — so a identidade de staff de
    # quem decide ou exclui (como o `revisor_id`) —, e as duas sao o registo do
    # experimento, so de acrescentar.
    "platform.module_decisions": "decisao por modulo de entrada: sem tenant, com a identidade de staff",
    "platform.module_experiment_exclusions": "tenant fora da coorte do experimento: um motivo e o staff",
    "servicos.services": "catalogo de servicos",
    "servicos.resources": "recursos do negocio",
    "servicos.availability_rules": "horarios do negocio",
    # KAM-061 (0045). O documento do indice e o catalogo normalizado da PME, e
    # vive com a oferta: quando ela sai, o consumidor poe-no invisivel, e a
    # purga dele segue a do catalogo. O lexico e de termos, e nunca de pessoas.
    "idx.search_doc": "catalogo normalizado: vida do catalogo",
    "idx.termo_canonico": "lexico PT-AO, sem pessoas",
    # KAM-062 (0049). Uma linha por alteracao do lexico: um numero, um booleano
    # e uma data, sem tenant e sem pessoa.
    "idx.norm_versao": "versao do lexico PT-AO, sem tenant nem pessoas",
    # KAM-199. Um relatorio do *gate* de avaliacao por linha: um resumo do
    # ficheiro, versoes e quatro metricas, sem tenant e sem pessoa.
    "idx.eval_relatorio": "relatorio do gate de avaliacao, sem tenant nem pessoas",
}


def classe(nome: str) -> Classe:
    """A classe pelo nome, ou `KeyError`."""
    for c in POLITICA:
        if c.nome == nome:
            return c
    raise KeyError(nome)


def tabelas_mapeadas(politica: Iterable[Classe] = POLITICA) -> dict[str, str]:
    """`tabela -> classe`, de todas as classes."""
    return {t.nome: c.nome for c in politica for t in c.tabelas}


def tabelas_ligadas(politica: Iterable[Classe] = POLITICA) -> frozenset[str]:
    """As tabelas que a politica diz que o `jobs.py` purga."""
    return frozenset(t.nome for c in politica for t in c.tabelas if t.ligada)


def validar(
    politica: tuple[Classe, ...] = POLITICA,
    sem_dados: Mapping[str, str] = SEM_DADOS_PESSOAIS,
) -> None:
    """Recusa a configuracao que torne a purga insegura.

    Cada regra tem um ensaio que a mostra a morder. As que importam mais:

    * o `erasure_ledger` e o `purge_log` **nunca** sao purgaveis: sem eles um
      restauro devolve titulares apagados e dados purgados sem que ninguem
      saiba que tem de os tirar outra vez;
    * uma classe fiscal nao tem prazo fixo — o prazo e o parametro;
    * uma tabela esta numa so classe, e nunca tambem em `SEM_DADOS_PESSOAIS`.
    """
    nomes: set[str] = set()
    vistas: set[str] = set()
    for c in politica:
        if c.nome in nomes:
            raise PoliticaInvalida(f"classe repetida: {c.nome}")
        nomes.add(c.nome)
        if c.estado != ESTADO_PROPOSTA:
            raise PoliticaInvalida(
                f"{c.nome}: o prazo e proposta ate o parecer o confirmar"
            )
        if c.mecanismo not in MECANISMOS:
            raise PoliticaInvalida(f"{c.nome}: mecanismo desconhecido {c.mecanismo}")
        if c.fiscal != (c.mecanismo == FISCAL):
            raise PoliticaInvalida(f"{c.nome}: fiscal e mecanismo fiscal andam juntos")
        if c.fiscal and c.prazo is not None:
            raise PoliticaInvalida(
                f"{c.nome}: uma classe fiscal nao tem prazo por omissao (CGT NAO VERIFICADO)"
            )
        if c.mecanismo in (APAGAR, LARGAR_PARTICAO, TTL_STO) and c.prazo is None:
            raise PoliticaInvalida(f"{c.nome}: uma classe que purga tem prazo")
        for t in c.tabelas:
            if t.nome in vistas:
                raise PoliticaInvalida(f"{t.nome} esta em mais do que uma classe")
            vistas.add(t.nome)
            if t.nome in sem_dados:
                raise PoliticaInvalida(f"{t.nome} esta numa classe e sem dados pessoais")
            if t.ligada and c.mecanismo not in MECANISMOS_EXECUTADOS:
                raise PoliticaInvalida(f"{t.nome}: ligada num mecanismo que o job nao corre")
            if t.ligada and c.mecanismo == FISCAL:
                raise PoliticaInvalida(f"{t.nome}: uma tabela fiscal nao se liga sem decisao")
            if not t.ligada and not t.pendencia:
                raise PoliticaInvalida(f"{t.nome}: por ligar sem dizer porque nem a quem")
    # A ausencia e do ensaio de catalogo (toda a tabela esta mapeada); aqui
    # recusa-se a presenca numa classe que purga. Uma politica reduzida, so com
    # as classes de um ensaio, nao as tem e nao as purga.
    for intocavel in ("platform.erasure_ledger", "platform.purge_log"):
        dona = tabelas_mapeadas(politica).get(intocavel)
        if dona is not None and classe_em(politica, dona).mecanismo != CONSERVAR:
            raise PoliticaInvalida(
                f"{intocavel} nao pode ser purgada: e o que impede um restauro de "
                "ressuscitar o que foi apagado"
            )


def classe_em(politica: Iterable[Classe], nome: str) -> Classe:
    for c in politica:
        if c.nome == nome:
            return c
    raise KeyError(nome)


def fiscal_retention_years(ambiente: Mapping[str, str] | None = None) -> int | None:
    """O prazo fiscal, ou `None`. **Sem omissao**, e `None` quer dizer recusar.

    Um valor que nao seja um inteiro entre 1 e 30 levanta: um prazo fiscal mal
    escrito que se lesse como nulo recusava em silencio, e um que se lesse como
    zero apagava tudo.
    """
    valor = (os.environ if ambiente is None else ambiente).get(VARIAVEL_FISCAL, "").strip()
    if not valor:
        return None
    if not valor.isdigit() or not 1 <= int(valor) <= 30:
        raise PoliticaInvalida(f"{VARIAVEL_FISCAL} tem de ser um inteiro entre 1 e 30")
    return int(valor)


def limite(
    c: Classe,
    agora: datetime,
    *,
    anos_fiscais: int | None = None,
    alargamento: Prazo | None = None,
) -> datetime | None:
    """O instante antes do qual a classe sai, ou `None` se a classe nao purga.

    `None` numa classe fiscal sem prazo e a recusa do criterio 4. O
    `alargamento` e o da PME (`conversas`), e nao passa do `maximo`.
    """
    if c.fiscal:
        return None if anos_fiscais is None else recuar_meses(agora, 12 * anos_fiscais)
    prazo = c.prazo
    if prazo is None:
        return None
    if alargamento is not None:
        if c.maximo is None or c.mecanismo != APAGAR:
            raise PoliticaInvalida(f"{c.nome}: nao admite alargamento")
        if alargamento.antes_de(agora) < c.maximo.antes_de(agora):
            raise PoliticaInvalida(f"{c.nome}: o alargamento passa do maximo")
        # Um «alargamento» mais curto do que o prazo encurtava-o: a PME pode
        # conservar mais tempo, e nao apagar mais cedo do que a politica.
        if alargamento.antes_de(agora) > prazo.antes_de(agora):
            raise PoliticaInvalida(f"{c.nome}: um alargamento nao encurta o prazo")
        prazo = alargamento
    return prazo.antes_de(agora)


__all__ = [
    "APAGAR",
    "CICLO_DO_REPOSITORIO",
    "CONSERVAR",
    "CONVERSAS_MAXIMO_DIAS",
    "DELEGADO",
    "ENCERRAMENTO",
    "ESTADO_PROPOSTA",
    "EXTERNO",
    "FISCAL",
    "LARGAR_PARTICAO",
    "MECANISMOS",
    "MECANISMOS_EXECUTADOS",
    "POLITICA",
    "SEM_DADOS_PESSOAIS",
    "TTL_STO",
    "VARIAVEL_FISCAL",
    "VERSAO_DA_POLITICA",
    "Classe",
    "PoliticaInvalida",
    "Prazo",
    "Tabela",
    "classe",
    "classe_em",
    "fiscal_retention_years",
    "limite",
    "recuar_meses",
    "tabelas_ligadas",
    "tabelas_mapeadas",
    "validar",
]
