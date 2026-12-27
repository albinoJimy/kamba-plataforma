"""Os avisos ao dono: encomenda nova, pagamento e stock baixo (KAM-434), cancelamento (KAM-399), e o nome
de um produto que uma pessoa da KAMBA decidiu (KAM-503), a limitacao da loja (KAM-529), o cliente que pediu
uma pessoa a uma loja sem o atendimento configurado (KAM-447), e o que a Meta diz do numero dela (KAM-441).

O `notifica: [dono]` do `registry/` diz que eventos avisam o dono. Cada um grava uma linha `dono`
na `platform.held_notices` (KAM-475) **antes** de se tentar o envio, numa transaccao propria: um
processo que caia a meio retoma do registo. Depois, na transaccao que marca o evento consumido,
sai **uma** mensagem com tudo o que esta por dar.

    a janela do dono esta aberta     sai logo, pela conversa dele, como o aviso do «paguei»
    ... e o dono esta ocupado        espera no maximo `PERIODO_S`, e sai tudo junto
    fechada, sem conversa, sem       nada sai: a linha fica `guardado`, ve-se no painel, e sai
      contacto                       quando ele escrever (`AvisosAoDono.ao_dono_escrever`)

**Quem espera e a entrega do evento** (`Adiar`), e nao uma tarefa com hora: a fila guarda-a, e uma
reentrega encontra a linha que ja la esta. **Nunca *template***, como nos outros avisos ao dono
(KAM-118 e KAM-368).

O modo da conversa do cliente nao entra em decisao nenhuma daqui. O texto faz-se quando sai, com o
estado de agora, e nao leva o nome nem o contacto do cliente. **O aviso de um pedido novo nao diz o
valor**: e o que o dono tem de ler no banco e escrever para confirmar o pagamento, e dito aqui
copiava-se daqui (decisao do fundador de 2026-12-25).

**Um pedido que espera pela loja (KAM-432) pede a resposta no lugar do «Novo pedido»**, com os botoes de
aceitar e recusar, e nao espera pelos avisos seguintes: tem um prazo.
"""

from __future__ import annotations

import asyncio
import datetime
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard
from kamba_core.eventos import Adiar
from kamba_core.eventos.entrega import SQL_ENVELOPE_DO_ARQUIVO

from .. import aprovacao_da_loja
from ..catalogo.regras import referencia_do_produto
from ..contexto import PERSONA_DONO
from ..metricas import METRICA_EVT_NOTIFICACOES, MetricasDoAgr
from ..tls import orcamento
from ..validador.normalizacao import kz_display
from ..validador.render import datahora_display
from .canal_ao_dono import textos_dos_numeros
from .envelope import Envelope
from .guardados import (
    CALADO,
    ENVIADO,
    GUARDADO,
    MOTIVO_JA_NAO_E,
    MOTIVO_JANELA,
    MOTIVO_SEM_ARQUIVO,
    MOTIVO_SUBSTITUIDO,
    pedido_do_evento,
)
from .handlers import TIPOS_PARA_O_DONO
from .notificacao import (
    ACCAO_AO_DONO,
    DESFECHO_DO_DONO,
    DESFECHO_DO_DONO_PENDENTE,
    chave_da_accao,
)

(
    ENCOMENDA_NOVA, PAGAMENTO, PAGAMENTO_MANUAL, STOCK_BAIXO, CANCELADA, EXCEPCAO, NOME_REVISTO, LIMITACAO, SEM_ATENDIMENTO,
    NUMERO,
) = (
    TIPOS_PARA_O_DONO
)
#: Os do cliente que cancelou, ou pediu para cancelar, e a paga que ficou sem stock (KAM-554). A loja
#: pode estar a preparar a encomenda: nunca esperam pelos seguintes.
CANCELAMENTOS: Final = (CANCELADA, EXCEPCAO)
PAGAMENTOS: Final = (PAGAMENTO, PAGAMENTO_MANUAL)

#: Quanto um aviso espera pelos seguintes quando o dono esta ocupado. *Proposta*. Abaixo dos dez
#: minutos ao fim dos quais o reconciliador repoe um evento por consumir.
PERIODO_S: Final = 300

#: Ate que tentativa se espera. Depois disso sai com o que houver, para que juntar avisos nunca
#: leve um evento a fila de mortos.
ULTIMA_ESPERA: Final = 3

#: Quanto se espera pelo arquivo de um evento, que se escreve na transaccao de quem o publica.
ESPERA_DO_ARQUIVO_S: Final = 5

#: Os motivos das linhas `dono`, ao lado dos do `guardados`.
MOTIVO_POR_ENVIAR: Final = "por_enviar"
MOTIVO_AVISADO: Final = "avisado"
MOTIVO_SEM_CONTACTO: Final = "sem_contacto_do_dono"
MOTIVO_SEM_CONVERSA: Final = "dono_sem_conversa"
MOTIVO_FORA_DO_BOT: Final = "dono_fora_do_assistente"
MOTIVO_JA_SABE: Final = "dono_ja_sabe"

#: O motivo do `avisar_o_dono` na forma da linha. O `AVISO_SEM_CONVERSA` separa-se depois: pode
#: faltar a conversa, ou o proprio contacto.
MOTIVOS: Final[Mapping[str, str]] = {
    orcamento.AVISO_JANELA_FECHADA: MOTIVO_JANELA,
    orcamento.AVISO_FORA_DO_BOT: MOTIVO_FORA_DO_BOT,
    orcamento.AVISO_SEM_CONVERSA: MOTIVO_SEM_CONVERSA,
}

#: Quantos avisos se leem de uma vez, e a partir de quantas encomendas cada uma passa a uma linha.
TECTO_DE_AVISOS: Final = 100
TECTO_COM_LINHAS: Final = 5
#: Quantas linhas de artigos se escrevem por encomenda, e quanto se escreve do nome de cada um.
TECTO_DE_ARTIGOS: Final = 10
TECTO_DO_NOME: Final = 60
#: Ate onde a mensagem cresce antes de se resumir o resto, abaixo dos 4096 da resposta.
TECTO_DA_MENSAGEM: Final = 3_500

#: O `STOCK_BAIXO_LIMIAR` do COM (`services/com/src/produtos/contrato.ts`), que emite o evento. Um
#: artigo que entretanto voltou a este numero ja nao esta baixo. Um ensaio confere os dois.
STOCK_BAIXO_LIMIAR: Final = 5

#: Os estados de uma encomenda que ja nao segue, e os de uma que ja se pagou.
CAIDAS: Final[Mapping[str, str]] = {
    "cancelada": "foi cancelado",
    "expirada": "expirou",
    "reembolso_pendente": "tem o reembolso pedido",
    "reembolsada": "foi reembolsado",
}
POR_PAGAR: Final = ("criada", "aguarda_pagamento", "pendente_confirmacao")

#: Os textos ao dono, aprovados pelo fundador a 2026-12-25 (KAM-480).
TEXTOS_AO_DONO: Final[Mapping[str, str]] = {
    "encomenda": "Novo pedido: {numero}",
    "encomenda_curta": "Novo pedido {numero}: {pagamento}.",
    "encomenda_sem_resposta": "O pedido {numero} entrou, mas a loja não o aceitou a tempo, e foi cancelado.",
    "encomenda_caida": "O pedido {numero} entrou, mas entretanto {porque}.",
    "artigo": "{qty} x {nome}",
    "mais_artigos": "e mais {n} linhas",
    "paga": "Já está pago.",
    "por_pagar": "Ainda por pagar.",
    "paga_curta": "já pago",
    "por_pagar_curta": "por pagar",
    "pagamento": "Pagamento confirmado do pedido {numero}: {valor}.",
    "pagamento_de_caida": "Atenção: o pedido {porque}. Veja-o no painel da loja.",
    # KAM-399, *proposta*.
    "cancelada": "O cliente cancelou o pedido {numero}, que ainda não estava pago. {ponto}",
    "pedido_de_cancelar": (
        "O cliente quer cancelar o pedido {numero}, já pago: {valor}. {ponto} Aceite ou recuse no "
        "painel da loja."
    ),
    # A loja aceita ou recusa na mesma, mas ja nao a consegue parar.
    "pedido_de_cancelar_tarde": (
        "O cliente quer cancelar o pedido {numero}, já pago: {valor}. Mas ele já saiu, ou já foi "
        "entregue. Fale com o cliente, e recuse o cancelamento no painel da loja."
    ),
    "cancelada_pela_regra": (
        "O pedido {numero}, já pago, foi cancelado porque o cliente o quis, como definiu para a sua "
        "loja. {ponto} Falta devolver {valor}.{devolvido} Reponha a quantidade dos artigos na página "
        "dos produtos, e veja o pedido no painel da loja."
    ),
    "ja_devolvido": " Já devolveu, ou tem por devolver, {valor} deste pedido: desconte-os.",
    # KAM-554, *proposta*. A regra 2 do pagamento tardio (`docs/tecnica/03` §6.6): o cliente ja leu que esta pago.
    "paga_sem_stock": (
        "Atenção: o pagamento do pedido {numero} chegou depois do prazo, e já não há stock que chegue para ele. O "
        "pedido está pago. Veja se tem os artigos. Se faltar algum, comece a preparar o pedido no painel da loja, em "
        "«Preparação», e registe aí o que falta."
    ),
    "por_comecar": "Ainda não estava em preparação.",
    "a_preparar": "Estava em preparação: não continue, e arrume os artigos.",
    "ja_pronta": "Já estava pronto: arrume os artigos.",
    "ponto_do_pedido_por_comecar": "Ainda não está em preparação.",
    "ponto_do_pedido_a_preparar": "Está em preparação.",
    "ponto_do_pedido_ja_pronta": "Já está pronto.",
    "stock": "Stock baixo: {nome}. Disponível: {disponivel}.",
    "esgotado": "Esgotado: {nome}.",
    # KAM-503, *proposta*.
    "nome_aprovado": (
        "A KAMBÁ aprovou o nome «{nome}». Para pôr o produto à venda, carregue outra vez o ficheiro no "
        "painel da loja, com a opção de pôr à venda marcada."
    ),
    # Nasceu no WhatsApp e ja nao tem resumo por confirmar, nem ficheiro para carregar.
    "nome_aprovado_a_mao": "A KAMBÁ aprovou o nome «{nome}». Para pôr o produto à venda, fale com a KAMBÁ.",
    "nome_aprovado_aqui": "A KAMBÁ aprovou o nome «{nome}». Para pôr o produto à venda, escreva aqui {referencia}.",
    "nome_recusado": (
        "A KAMBÁ não aceitou o nome «{nome}», e o produto continua fora da venda. Para o vender, envie-o "
        "outra vez com outro nome."
    ),
    # KAM-529, *proposta*. Nunca dizem o que a regra mediu (KAM-097, criterio 9).
    "limitacao_aplicada": (
        "A sua loja está limitada: por agora não pode pôr produtos novos à venda, e cada pedido tem o valor "
        "máximo de uma loja nova. O que já está à venda continua. Foi uma medida automática, para proteger os "
        "clientes. No painel da loja, em «Canal», pode pedir que uma pessoa da KAMBÁ a reveja."
    ),
    "limitacao_decidida": (
        "A sua loja está limitada: por agora não pode pôr produtos novos à venda, e cada pedido tem o valor "
        "máximo de uma loja nova. O que já está à venda continua. Foi uma pessoa da KAMBÁ que o decidiu. No "
        "painel da loja, em «Canal», pode pedir que outra pessoa a reveja."
    ),
    "limitacao_avisada": (
        "O programa que protege os clientes está a acompanhar a actividade da sua loja. Nada mudou: pode "
        "continuar a vender e a receber."
    ),
    "por_marcar_um": (
        "Tem um pedido antigo, já pago, por marcar como entregue. Se já o entregou, marque-o no painel da loja, "
        "em «Preparação»."
    ),
    "por_marcar": (
        "Tem {n} pedidos antigos, já pagos, por marcar como entregues. Se já os entregou, marque-os no painel "
        "da loja, em «Preparação»."
    ),
    "limitacao_levantada": (
        "Uma pessoa da KAMBÁ reviu a sua loja e levantou a limitação. Já pode pôr produtos novos à venda."
    ),
    "limitacao_mantida": (
        "Uma pessoa da KAMBÁ reviu a sua loja, e a limitação mantém-se. Se tiver dúvidas, fale com a KAMBÁ."
    ),
    # KAM-447, *proposta*. A configuracao e da KAMBA: ao dono diz-se com quem falar. No passado, porque o aviso
    # pode esperar pela janela dele, e daqui nao se ve o cofre: a loja pode ja estar configurada.
    "sem_atendimento_um": (
        "Um cliente pediu para falar com uma pessoa da loja, e o pedido não chegou a ninguém, porque o atendimento "
        "da sua loja não estava configurado. Se ainda não tratou disso, fale com a KAMBÁ."
    ),
    "sem_atendimento": (
        "{n} clientes pediram para falar com uma pessoa da loja, e os pedidos não chegaram a ninguém, porque o "
        "atendimento da sua loja não estava configurado. Se ainda não tratou disso, fale com a KAMBÁ."
    ),
    "varios": "Tem {n} avisos da sua loja.",
    "mais_avisos": "E mais {n}. Veja tudo no painel da loja.",
}

SQL_LIMITACAO: Final = "SELECT automatica, recurso FROM platform.loja_limitacao()"

#: Os sete dias sao os do `diasParaNaoEntrega` da politica de risco (KAM-097), e nao se dizem ao dono.
SQL_POR_MARCAR: Final = """
  SELECT count(*) FROM platform.orders_mirror
   WHERE tenant_id = %s AND estado = 'paga' AND entregue_at IS NULL AND paga_at < %s::timestamptz - interval '7 days'
"""

#: KAM-447. Das conversas destes avisos, as que ninguem chegou a atender. So as dos avisos: um Chatwoot em baixo
#: tambem deixa passagens `degraded`, e nao e falta de configuracao. A `timeout` conta: o cliente pediu na
#: mesma, e o dono pode ler isto no dia seguinte. A `cancelled` nao: o cliente voltou ao assistente. *Proposta*: os
#: sete dias.
SQL_SEM_ATENDIMENTO: Final = """
  SELECT count(DISTINCT conversation_id) FROM platform.handoffs
   WHERE tenant_id = %s AND conversation_id = ANY(%s) AND status IN ('degraded', 'timeout') AND external_id IS NULL
     AND opened_at > %s::timestamptz - interval '7 days'
"""

#: Um evento ja consumido (com a flag desligada, por exemplo) que volte da fila nao da aviso.
SQL_REGISTAR: Final = """
  INSERT INTO platform.held_notices
    (tenant_id, consumer, event_id, destinatario, tipo, order_id, estado, motivo)
  SELECT %s, %s, %s::uuid, 'dono', %s, %s::uuid, 'guardado', 'por_enviar'
   WHERE NOT EXISTS (SELECT 1 FROM platform.events_consumed c
                      WHERE c.consumer = %s AND c.event_id = %s::uuid)
      ON CONFLICT (tenant_id, consumer, event_id, destinatario) DO NOTHING
"""

#: O que esta por dar ao dono, trancado: de dois eventos ao mesmo tempo, o segundo espera pelo
#: primeiro e ja so ve o que sobrou.
SQL_POR_DAR: Final = """
  SELECT consumer, event_id::text, tipo, order_id::text, supressoes, criado_at
    FROM platform.held_notices
   WHERE tenant_id = %s AND destinatario = 'dono' AND estado = 'guardado'
   ORDER BY criado_at, event_id
   LIMIT %s
     FOR UPDATE
"""

SQL_QUANTOS_POR_DAR: Final = (
    "SELECT count(*) FROM platform.held_notices "
    "WHERE tenant_id = %s AND destinatario = 'dono' AND estado = 'guardado'"
)

#: O dono esta a responder a um cliente? E quando saiu o ultimo aviso?
SQL_OCUPADO: Final = """
  SELECT EXISTS (SELECT 1 FROM platform.conversations c
                  WHERE c.tenant_id = %s AND c.mode = 'dono'),
         (SELECT max(h.mudado_at) FROM platform.held_notices h
           WHERE h.tenant_id = %s AND h.destinatario = 'dono' AND h.estado = 'enviado')
"""

SQL_ENCOMENDAS: Final = """
  SELECT id::text, numero_publico, estado, total_minor, lines_snapshot, confirmacao_dono, confirmacao_dono_ate,
         excepcao IS NOT DISTINCT FROM 'pagamento_tardio_sem_stock'
    FROM platform.orders_mirror
   WHERE tenant_id = %s AND id = ANY(%s::uuid[])
"""

#: KAM-432. Algum destes avisos e de um pedido que espera pela loja? Esses tem um prazo a correr.
SQL_HA_POR_ACEITAR: Final = """
  SELECT 1 FROM platform.orders_mirror
   WHERE tenant_id = %s AND id = ANY(%s::uuid[]) AND estado = 'criada' AND confirmacao_dono = 'pendente'
     AND confirmacao_dono_ate IS NOT NULL
   LIMIT 1
"""

#: As encomendas cuja ultima confirmacao de pagamento foi do proprio dono: ja sabe, porque foi ele.
SQL_CONFIRMADAS_PELO_DONO: Final = """
  SELECT c.order_id::text
    FROM platform.payment_charges c
    JOIN LATERAL (SELECT m.actor_contact_id FROM platform.manual_confirmations m
                   WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id AND m.decisao = 'confirma'
                   ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) u ON true
    JOIN platform.contacts k ON k.tenant_id = c.tenant_id AND k.contact_id = u.actor_contact_id
   WHERE c.tenant_id = %s AND c.order_id = ANY(%s::uuid[]) AND k.papel = 'dono'
"""

#: KAM-399. Em que ponto estava a preparacao de cada uma, e o ultimo pedido de cancelamento dela. O que se
#: desconta sao os artigos que faltaram e ja se devolveram (KAM-406), e as partes que a loja disse que
#: devolvia ao corrigi-la (KAM-411), menos as que foram engano: o caso das outras segue na mesma.
SQL_CANCELAMENTOS: Final = """
  SELECT o.id::text, p.estado, r.id IS NOT NULL, r.decisao, r.decidido_por,
         (SELECT coalesce(sum(m.valor_minor), 0) FROM platform.order_missing_items m
           WHERE m.tenant_id = o.tenant_id AND m.order_id = o.id AND m.resolucao = 'seguir_sem_ele'
             AND m.devolvida_at IS NOT NULL)
         + (SELECT coalesce(sum(x.valor_minor), 0) FROM platform.order_corrections x
             WHERE x.tenant_id = o.tenant_id AND x.order_id = o.id AND x.tipo = 'reembolso_parcial'
               AND NOT EXISTS (
                     SELECT 1 FROM platform.refund_cases f
                       JOIN platform.refund_decisions d ON d.tenant_id = f.tenant_id AND d.refund_case_id = f.id
                      WHERE f.tenant_id = x.tenant_id AND f.pedido_evento_id = x.pedido_evento_id
                        AND d.desfecho = 'engano'))
    FROM platform.orders_mirror o
    LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
    LEFT JOIN LATERAL (SELECT c.id, c.decisao, c.decidido_por FROM platform.order_cancel_requests c
                        WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id
                        ORDER BY c.pedido_at DESC, c.id DESC LIMIT 1) r ON true
   WHERE o.tenant_id = %s AND o.id = ANY(%s::uuid[])
"""
#: O `decidido_por` de um pedido que a regra da loja aceitou (`services/com/src/cancelamento`).
PELA_REGRA: Final = "regra_da_loja"
_PONTO: Final[Mapping[str | None, str]] = {
    None: "por_comecar",
    "em_preparacao": "a_preparar",
    "em_conferencia": "a_preparar",
    "pronta": "ja_pronta",
}

SQL_ARTIGOS: Final = """
  SELECT sku, nome, stock_quantidade - stock_reservada
    FROM platform.offer_terms
   WHERE tenant_id = %s AND sku = ANY(%s) AND deleted_at IS NULL
"""

#: KAM-503. O nome de agora, e o que se decidiu dele: `NULL` se ja se pode publicar. A ingestao e a do WhatsApp
#: que ficou parada nesse nome, se foi por la que o produto nasceu.
SQL_NOMES: Final = """
  SELECT o.sku, o.nome, platform.oferta_publicavel(o.tenant_id, o.sku, o.nome),
         (SELECT i.id::text FROM platform.catalog_ingestions i
           WHERE i.tenant_id = o.tenant_id AND i.sku = o.sku AND i.estado = 'bloqueada_categoria'
             AND i.extraido -> 'nome' ->> 'valor' = o.nome
           ORDER BY i.atualizado_at DESC LIMIT 1),
         EXISTS (SELECT 1 FROM platform.catalog_ingestions i WHERE i.tenant_id = o.tenant_id AND i.sku = o.sku)
    FROM platform.offer_terms o
   CROSS JOIN LATERAL (
         SELECT coalesce((SELECT s.sujeito_ref FROM platform.screening_decision s
                           WHERE s.tenant_id = o.tenant_id AND s.sujeito_tipo = 'categoria'
                           ORDER BY s.criado_at DESC, s.id DESC LIMIT 1), '') AS categoria) c
   WHERE EXISTS (SELECT 1 FROM platform.screening_decision s
                  WHERE s.tenant_id = o.tenant_id AND s.sujeito_tipo = 'produto' AND s.sujeito_ref = o.sku
                    AND s.origem = 'humano'
                    AND s.conteudo_sha256 = platform.conteudo_sha256_do_produto(c.categoria, o.nome))
     AND o.tenant_id = %s AND o.sku = ANY(%s) AND o.deleted_at IS NULL AND o.estado IN ('rascunho', 'pausado')
"""

SQL_HA_DONO: Final = (
    "SELECT 1 FROM platform.contacts WHERE tenant_id = %s AND papel = 'dono' "
    "AND erased_at IS NULL AND merged_into IS NULL LIMIT 1"
)

SQL_MUDAR: Final = """
  UPDATE platform.held_notices
     SET estado = %s, motivo = %s, mudado_at = now()
   WHERE tenant_id = %s AND destinatario = 'dono' AND estado = 'guardado'
     AND event_id = ANY(%s::uuid[])
"""


@dataclass(frozen=True, slots=True)
class PorDar:
    consumer: str
    event_id: str
    tipo: str
    order_id: str | None
    supressoes: int
    criado_at: datetime.datetime


@dataclass(frozen=True, slots=True)
class _Encomenda:
    numero: str
    estado: str
    total_minor: int
    linhas: tuple[Mapping[str, Any], ...]
    confirmacao: str = "nao_aplicavel"
    #: KAM-432. Ate quando a loja responde. `None` se nunca esperou por ela, ou so os quinze minutos.
    ate: datetime.datetime | None = None
    #: KAM-554. Pagou-se depois do prazo, e o COM ja nao conseguiu reservar os artigos.
    sem_stock: bool = False

    @property
    def por_aceitar(self) -> bool:
        return self.estado == "criada" and self.confirmacao == "pendente" and self.ate is not None


def _linhas(valor: Any) -> tuple[Mapping[str, Any], ...]:
    return tuple(json.loads(valor) if isinstance(valor, str) else valor)


def _nome(valor: Any) -> str:
    nome = " ".join(str(valor).split())
    return nome if len(nome) <= TECTO_DO_NOME else nome[: TECTO_DO_NOME - 1].rstrip() + "…"


def registar(cursor: Any, *, consumidor: str, envelope: Envelope) -> None:
    """A linha do aviso, antes de o tentar. Uma reentrega nao grava segunda."""
    cursor.execute(
        SQL_REGISTAR,
        (
            envelope.tenant_id, consumidor, envelope.id, envelope.tipo, pedido_do_evento(envelope),
            consumidor, envelope.id,
        ),
    )


def _payload(cursor: Any, event_id: str) -> Mapping[str, Any] | None:
    cursor.execute(SQL_ENVELOPE_DO_ARQUIVO, (event_id,))
    linha = cursor.fetchone()
    if linha is None:
        return None
    envelope = json.loads(linha[0]) if isinstance(linha[0], str) else linha[0]
    return envelope["payload"]


def _artigos(e: _Encomenda) -> list[str]:
    linhas = [
        TEXTOS_AO_DONO["artigo"].format(qty=linha["qty"], nome=_nome(linha.get("nome") or linha["sku"]))
        for linha in e.linhas[:TECTO_DE_ARTIGOS]
    ]
    if len(e.linhas) > TECTO_DE_ARTIGOS:
        linhas.append(TEXTOS_AO_DONO["mais_artigos"].format(n=len(e.linhas) - TECTO_DE_ARTIGOS))
    return linhas


def _bloco_da_encomenda(e: _Encomenda, *, paga: bool, curto: bool) -> str:
    t = TEXTOS_AO_DONO
    if e.estado in CAIDAS and e.ate is not None and e.confirmacao == "expirada":
        return t["encomenda_sem_resposta"].format(numero=e.numero)
    if e.por_aceitar:
        ate = datahora_display(e.ate.isoformat())
        da_loja = aprovacao_da_loja.TEXTOS_AO_DONO
        if curto:
            return da_loja["pedido_curto"].format(numero=e.numero, ate=ate)
        return "\n".join((da_loja["pedido"].format(numero=e.numero), *_artigos(e), da_loja["ate"].format(ate=ate)))
    if e.estado in CAIDAS:
        return t["encomenda_caida"].format(numero=e.numero, porque=CAIDAS[e.estado])
    if curto:
        return t["encomenda_curta"].format(
            numero=e.numero, pagamento=t["paga_curta" if paga else "por_pagar_curta"]
        )
    return "\n".join(
        (
            t["encomenda"].format(numero=e.numero),
            *_artigos(e),
            t["paga" if paga else "por_pagar"],
        )
    )


def _linha_do_pagamento(cursor: Any, encomenda: _Encomenda, aviso: PorDar) -> str:
    payload = _payload(cursor, aviso.event_id)
    valor = encomenda.total_minor if payload is None else int(payload["valor_minor"])
    return TEXTOS_AO_DONO["pagamento"].format(numero=encomenda.numero, valor=kz_display(valor))


def _do_cancelamento(encomenda: _Encomenda, lido: tuple[Any, ...], *, por_pagar: bool) -> str | None:
    """O que o dono tem de saber do cancelamento, com o estado de agora, ou `None` se ja decidiu.

    Ou da paga fora do prazo que ficou sem stock (KAM-554), que vem no mesmo tipo de evento. So se cala com
    ela pronta: uma em preparacao pode ter comecado antes de o prazo acabar e de o stock ir para outro.

    `por_pagar` e a que o cliente cancelou antes de pagar, que nunca volta a seguir: a loja tem de
    parar de a preparar mesmo que entretanto chegue um pagamento.
    """
    preparacao, ha_pedido, decisao, por, devolvido = lido
    ponto = _PONTO[preparacao]
    t = TEXTOS_AO_DONO
    valores = {"numero": encomenda.numero, "valor": kz_display(encomenda.total_minor), "ponto": t[ponto]}
    if por_pagar:
        return t["cancelada"].format(**valores)
    if ha_pedido and por == PELA_REGRA:
        ja = t["ja_devolvido"].format(valor=kz_display(int(devolvido))) if devolvido else ""
        return t["cancelada_pela_regra"].format(**valores, devolvido=ja)
    if ha_pedido and decisao is None and encomenda.estado not in (*CAIDAS, "paga"):
        return t["pedido_de_cancelar_tarde"].format(**valores)
    partes: list[str] = []
    if ha_pedido and decisao is None and encomenda.estado not in CAIDAS:
        partes.append(t["pedido_de_cancelar"].format(**{**valores, "ponto": t[f"ponto_do_pedido_{ponto}"]}))
    if encomenda.sem_stock and encomenda.estado == "paga" and preparacao != "pronta":
        partes.append(t["paga_sem_stock"].format(numero=encomenda.numero))
    return "\n".join(partes) or None


def _ler_encomendas(cursor: Any, tenant_id: str, ids: list[str]) -> dict[str, _Encomenda]:
    if not ids:
        return {}
    cursor.execute(SQL_ENCOMENDAS, (tenant_id, ids))
    return {
        i: _Encomenda(str(n), str(e), int(t), _linhas(linhas), str(c), ate, bool(sem_stock))
        for i, n, e, t, linhas, c, ate, sem_stock in cursor.fetchall()
    }


def _ja_respondeu(e: _Encomenda) -> bool:
    return e.ate is not None and e.confirmacao in ("confirmada", "recusada")


def _das_encomendas(
    cursor: Any, tenant_id: str, avisos: list[PorDar]
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]], dict[str, str]]:
    """Um bloco por encomenda, com a encomenda nova e o pagamento dela juntos.

    O ultimo e o numero de cada uma que espera pela resposta da loja (KAM-432).
    """
    grupos: dict[str, list[PorDar]] = {}
    for aviso in avisos:
        grupos.setdefault(str(aviso.order_id), []).append(aviso)
    lidas = _ler_encomendas(cursor, tenant_id, list(grupos))
    do_dono: set[str] = set()
    manuais = [i for i, g in grupos.items() if any(a.tipo == PAGAMENTO_MANUAL for a in g)]
    if manuais:
        cursor.execute(SQL_CONFIRMADAS_PELO_DONO, (tenant_id, manuais))
        do_dono = {str(i) for (i,) in cursor.fetchall()}
    cancelamentos: dict[str, tuple[Any, ...]] = {}
    canceladas = [i for i, g in grupos.items() if any(a.tipo in CANCELAMENTOS for a in g)]
    if canceladas:
        cursor.execute(SQL_CANCELAMENTOS, (tenant_id, canceladas))
        cancelamentos = {str(i): tuple(resto) for i, *resto in cursor.fetchall()}
    novas = sum(any(a.tipo == ENCOMENDA_NOVA for a in g) for g in grupos.values())
    blocos: list[tuple[str, list[PorDar]]] = []
    calados: list[tuple[PorDar, str]] = []
    for order_id, grupo in grupos.items():
        encomenda = lidas.get(order_id)
        if encomenda is None:
            calados += [(a, MOTIVO_JA_NAO_E) for a in grupo]
            continue
        nova = any(a.tipo == ENCOMENDA_NOVA for a in grupo)
        # So o pagamento que o dono confirmou e que ele ja sabe: o do fornecedor pode ser outro.
        dele = [a for a in grupo if a.tipo == PAGAMENTO_MANUAL and order_id in do_dono]
        pagamentos = [a for a in grupo if a.tipo in PAGAMENTOS and a not in dele]
        caida = CAIDAS.get(encomenda.estado)
        partes: list[str] = []
        do_cancelar = [a for a in grupo if a.tipo in CANCELAMENTOS]
        cancelamento = None
        if do_cancelar:
            por_pagar = any(a.tipo == CANCELADA for a in do_cancelar)
            cancelamento = _do_cancelamento(encomenda, cancelamentos[order_id], por_pagar=por_pagar)
        if cancelamento is None:
            calados += [(a, MOTIVO_JA_NAO_E) for a in do_cancelar]
            do_cancelar = []
        if cancelamento is not None and caida:
            # Diz tudo o que o «entrou, mas entretanto foi cancelada» dizia, e em que ponto estava.
            partes.append(cancelamento)
            calados += [] if nova else [(a, MOTIVO_JA_SABE) for a in dele]
        elif nova and _ja_respondeu(encomenda) and not pagamentos:
            # KAM-432: a loja aceitou ou recusou no painel antes de este aviso sair. Ja sabe do pedido.
            calados += [(a, MOTIVO_JA_SABE) for a in grupo if a.tipo not in CANCELAMENTOS]
        elif nova:
            paga = bool(pagamentos or dele) or encomenda.estado not in POR_PAGAR
            partes.append(_bloco_da_encomenda(encomenda, paga=paga, curto=novas > TECTO_COM_LINHAS))
        else:
            calados += [(a, MOTIVO_JA_SABE) for a in dele]
        if pagamentos and (not nova or caida or len(pagamentos) > 1):
            partes += [_linha_do_pagamento(cursor, encomenda, a) for a in pagamentos]
            if caida:
                partes.append(TEXTOS_AO_DONO["pagamento_de_caida"].format(porque=caida))
        if cancelamento is not None and not caida:
            partes.append(cancelamento)
        if partes:
            ditos = [a for a in grupo if a.tipo not in CANCELAMENTOS] if nova else pagamentos
            blocos.append(("\n".join(partes), [*ditos, *do_cancelar]))
    return blocos, calados, {i: e.numero for i, e in lidas.items() if e.por_aceitar}


def _por_sku(
    cursor: Any, avisos: list[PorDar], agora: datetime.datetime, *, pode_esperar: bool, campo: str = "sku"
) -> tuple[dict[str, PorDar], list[tuple[PorDar, str]]]:
    """O ultimo aviso de cada artigo, pelo `campo` do evento, e os que nao se dizem."""
    por_sku: dict[str, PorDar] = {}
    calados: list[tuple[PorDar, str]] = []
    for aviso in avisos:
        payload = _payload(cursor, aviso.event_id)
        if payload is None:
            if (agora - aviso.criado_at).total_seconds() > PERIODO_S:
                calados.append((aviso, MOTIVO_SEM_ARQUIVO))
            elif pode_esperar:
                raise Adiar(ESPERA_DO_ARQUIVO_S, "o arquivo do evento ainda nao se le")
            continue
        anterior = por_sku.pop(str(payload[campo]), None)
        if anterior is not None:
            calados.append((anterior, MOTIVO_SUBSTITUIDO))
        por_sku[str(payload[campo])] = aviso
    return por_sku, calados


def _do_stock(
    cursor: Any,
    tenant_id: str,
    avisos: list[PorDar],
    agora: datetime.datetime,
    *,
    pode_esperar: bool,
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]]]:
    """Um bloco por artigo, com o stock de agora."""
    por_sku, calados = _por_sku(cursor, avisos, agora, pode_esperar=pode_esperar)
    if not por_sku:
        return [], calados
    cursor.execute(SQL_ARTIGOS, (tenant_id, list(por_sku)))
    artigos = {str(sku): (nome, disponivel) for sku, nome, disponivel in cursor.fetchall()}
    blocos: list[tuple[str, list[PorDar]]] = []
    for sku, aviso in por_sku.items():
        nome, disponivel = artigos.get(sku, (None, None))
        if disponivel is None or disponivel >= STOCK_BAIXO_LIMIAR:
            calados.append((aviso, MOTIVO_JA_NAO_E))
            continue
        chave = "esgotado" if disponivel <= 0 else "stock"
        texto = TEXTOS_AO_DONO[chave].format(nome=_nome(nome), disponivel=disponivel)
        blocos.append((texto, [aviso]))
    return blocos, calados


def _dos_nomes(
    cursor: Any,
    tenant_id: str,
    avisos: list[PorDar],
    agora: datetime.datetime,
    *,
    pode_esperar: bool,
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]]]:
    """Um bloco por nome decidido (KAM-503). Um nome que o dono ja mudou, ou ja pos a venda, nao se diz."""
    por_sku, calados = _por_sku(cursor, avisos, agora, pode_esperar=pode_esperar)
    if not por_sku:
        return [], calados
    cursor.execute(SQL_NOMES, (tenant_id, list(por_sku)))
    lidos = {str(sku): resto for sku, *resto in cursor.fetchall()}
    blocos: list[tuple[str, list[PorDar]]] = []
    for sku, aviso in por_sku.items():
        nome, motivo, ingestao, do_whatsapp = lidos.get(sku, (None, "ja_nao_esta", None, False))
        if motivo is None and ingestao is not None:
            chave = "nome_aprovado_aqui"
        elif motivo is None and do_whatsapp:
            chave = "nome_aprovado_a_mao"
        else:
            chave = {None: "nome_aprovado", "bloqueada": "nome_recusado"}.get(motivo, "")
        if not chave:
            calados.append((aviso, MOTIVO_JA_NAO_E))
            continue
        referencia = "" if ingestao is None else referencia_do_produto(ingestao)
        blocos.append((TEXTOS_AO_DONO[chave].format(nome=_nome(nome), referencia=referencia), [aviso]))
    return blocos, calados


def _limitacao_em_vigor(cursor: Any) -> tuple[str, ...]:
    """As mudancas que dizem como a loja esta agora, por ordem de preferencia."""
    cursor.execute(SQL_LIMITACAO)
    linha = cursor.fetchone()
    if linha is None:
        return ("levantada", "avisada")
    automatica, recurso = linha
    base = "aplicada" if automatica else "decidida"
    return ("mantida", base) if recurso == "mantido" else (base,)


def _da_limitacao(
    cursor: Any, tenant_id: str, avisos: list[PorDar], agora: datetime.datetime, *, pode_esperar: bool
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]]]:
    """Uma so mudanca da limitacao da loja (KAM-529): a que diz como ela esta agora.

    A ordem do registo nao serve: a fila entrega dois eventos ao mesmo tempo, e o dono lia «Nada mudou» de uma loja
    limitada. As que ja nao sao verdade calam-se, e a que o for traz o seu proprio evento.
    """
    if not avisos:
        return [], []
    lidos = [(a, _payload(cursor, a.event_id)) for a in avisos]
    por_ler = [a for a, payload in lidos if payload is None]
    if any((agora - a.criado_at).total_seconds() <= PERIODO_S for a in por_ler):
        if pode_esperar:
            raise Adiar(ESPERA_DO_ARQUIVO_S, "o arquivo do evento ainda nao se le")
        return [], []
    calados = [(a, MOTIVO_SEM_ARQUIVO) for a in por_ler]
    vivos = {payload["mudanca"]: a for a, payload in lidos if payload is not None}
    dita = next((m for m in _limitacao_em_vigor(cursor) if m in vivos), None)
    escolhido = None if dita is None else vivos[dita]
    calados += [(a, MOTIVO_SUBSTITUIDO) for a, payload in lidos if payload is not None and a is not escolhido]
    if escolhido is None:
        return [], calados
    texto = TEXTOS_AO_DONO[f"limitacao_{dita}"]
    if dita == "avisada":
        cursor.execute(SQL_POR_MARCAR, (tenant_id, agora))
        n = int(cursor.fetchone()[0])
        if n:
            texto += " " + TEXTOS_AO_DONO["por_marcar_um" if n == 1 else "por_marcar"].format(n=n)
    return [(texto, [escolhido])], calados


def _do_atendimento(
    cursor: Any, tenant_id: str, avisos: list[PorDar], agora: datetime.datetime, *, pode_esperar: bool
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]]]:
    """Um so bloco com os clientes a quem ninguem respondeu (KAM-447), pelo estado de agora."""
    if not avisos:
        return [], []
    lidos = [(a, _payload(cursor, a.event_id)) for a in avisos]
    por_ler = [a for a, payload in lidos if payload is None]
    if any((agora - a.criado_at).total_seconds() <= PERIODO_S for a in por_ler):
        if pode_esperar:
            raise Adiar(ESPERA_DO_ARQUIVO_S, "o arquivo do evento ainda nao se le")
        return [], []
    calados = [(a, MOTIVO_SEM_ARQUIVO) for a in por_ler]
    vivos = [a for a, payload in lidos if payload is not None]
    conversas = [str(payload["conversation_id"]) for _, payload in lidos if payload is not None]
    cursor.execute(SQL_SEM_ATENDIMENTO, (tenant_id, conversas, agora))
    n = int(cursor.fetchone()[0])
    if n == 0:
        return [], calados + [(a, MOTIVO_JA_NAO_E) for a in vivos]
    return [(TEXTOS_AO_DONO["sem_atendimento_um" if n == 1 else "sem_atendimento"].format(n=n), vivos)], calados


def _do_numero(
    cursor: Any, tenant_id: str, avisos: list[PorDar], agora: datetime.datetime, *, pode_esperar: bool
) -> tuple[list[tuple[str, list[PorDar]]], list[tuple[PorDar, str]]]:
    """Um bloco por numero da loja, com o que esta em vigor agora (KAM-441)."""
    por_numero, calados = _por_sku(cursor, avisos, agora, pode_esperar=pode_esperar, campo="phone_number_id")
    if not por_numero:
        return [], calados
    textos = textos_dos_numeros(cursor, tenant_id, list(por_numero), agora)
    calados += [(a, MOTIVO_JA_NAO_E) for n, a in por_numero.items() if n not in textos]
    return [(textos[n], [a]) for n, a in por_numero.items() if n in textos], calados


def _mensagem(blocos: list[str], por_ler: int) -> tuple[str, int]:
    """O texto, e quantos blocos leva. Um aviso sai como e; varios levam uma linha a abrir.

    O que nao cabe, e os `por_ler` que ficaram na base, diz-se: continua por dar, e ve-se no painel.
    """
    total = len(blocos) + por_ler
    if total == 1:
        return blocos[0], 1
    mensagem = TEXTOS_AO_DONO["varios"].format(n=total)
    escritos = 0
    for bloco in blocos:
        if len(mensagem) + len(bloco) > TECTO_DA_MENSAGEM:
            break
        mensagem = f"{mensagem}\n\n{bloco}"
        escritos += 1
    if escritos < total:
        resto = TEXTOS_AO_DONO["mais_avisos"].format(n=total - escritos)
        mensagem = f"{mensagem}\n\n{resto}"
    return mensagem, escritos


def _mudar(cursor: Any, tenant_id: str, avisos: Iterable[PorDar], estado: str, motivo: str) -> None:
    ids = [a.event_id for a in avisos]
    if ids:
        cursor.execute(SQL_MUDAR, (estado, motivo, tenant_id, ids))


def _ha_por_aceitar(cursor: Any, tenant_id: str, avisos: list[PorDar]) -> bool:
    ids = [a.order_id for a in avisos if a.tipo == ENCOMENDA_NOVA and a.order_id is not None]
    if not ids:
        return False
    cursor.execute(SQL_HA_POR_ACEITAR, (tenant_id, ids))
    return cursor.fetchone() is not None


def _espera(
    cursor: Any, tenant_id: str, mais_antigo: datetime.datetime, agora: datetime.datetime
) -> int:
    """Quantos segundos faltam ao mais antigo, se o dono esta ocupado. Zero e «sai ja»."""
    cursor.execute(SQL_OCUPADO, (tenant_id, tenant_id))
    a_responder, ultimo = cursor.fetchone()
    periodo = datetime.timedelta(seconds=PERIODO_S)
    if not a_responder and (ultimo is None or agora - ultimo >= periodo):
        return 0
    return max(0, int((mais_antigo + periodo - agora).total_seconds()))


def entregar(
    cursor: Any,
    tenant_id: str,
    agora: datetime.datetime,
    *,
    pode_esperar: bool,
    suprimido: Callable[[str], None] | None = None,
) -> tuple[str, int]:
    """Uma mensagem com tudo o que esta por dar ao dono. Devolve o desfecho, e quantos conta.

    `dono` com quantos avisos sairam nela, que sao zero se outra entrega ja os deu ou se ja nenhum
    era verdade; `dono_pendente` com um, se algum ficou por dar.

    Levanta `Adiar` quando e melhor esperar pelos seguintes, e so com `pode_esperar`. Corre na
    transaccao de quem chama.
    """
    cursor.execute(SQL_POR_DAR, (tenant_id, TECTO_DE_AVISOS))
    por_dar = [
        PorDar(str(c), str(e), str(t), None if o is None else str(o), int(s), quando)
        for c, e, t, o, s, quando in cursor.fetchall()
    ]
    if not por_dar:
        return DESFECHO_DO_DONO, 0
    if pode_esperar and not any(a.tipo in CANCELAMENTOS for a in por_dar) and not _ha_por_aceitar(cursor, tenant_id, por_dar):
        espera = _espera(cursor, tenant_id, por_dar[0].criado_at, agora)
        if espera:
            raise Adiar(espera, "avisos ao dono a juntar")
    das_encomendas, calados, por_aceitar = _das_encomendas(
        cursor, tenant_id, [a for a in por_dar if a.order_id is not None]
    )
    do_stock, sem_efeito = _do_stock(
        cursor,
        tenant_id,
        [a for a in por_dar if a.tipo == STOCK_BAIXO],
        agora,
        pode_esperar=pode_esperar,
    )
    dos_nomes, nomes_calados = _dos_nomes(
        cursor,
        tenant_id,
        [a for a in por_dar if a.tipo == NOME_REVISTO],
        agora,
        pode_esperar=pode_esperar,
    )
    da_limitacao, limitacao_calada = _da_limitacao(
        cursor, tenant_id, [a for a in por_dar if a.tipo == LIMITACAO], agora, pode_esperar=pode_esperar
    )
    do_atendimento, atendimento_calado = _do_atendimento(
        cursor, tenant_id, [a for a in por_dar if a.tipo == SEM_ATENDIMENTO], agora, pode_esperar=pode_esperar
    )
    do_numero, numeros_calados = _do_numero(
        cursor, tenant_id, [a for a in por_dar if a.tipo == NUMERO], agora, pode_esperar=pode_esperar
    )
    sem_efeito += nomes_calados + limitacao_calada + atendimento_calado + numeros_calados
    for aviso, motivo in (*calados, *sem_efeito):
        _mudar(cursor, tenant_id, (aviso,), CALADO, motivo)
    blocos = do_numero + da_limitacao + do_atendimento + das_encomendas + do_stock + dos_nomes
    if not blocos:
        ficou = len(calados) + len(sem_efeito) < len(por_dar)
        return (DESFECHO_DO_DONO_PENDENTE, 1) if ficou else (DESFECHO_DO_DONO, 0)
    por_ler = 0
    if len(por_dar) == TECTO_DE_AVISOS:
        cursor.execute(SQL_QUANTOS_POR_DAR, (tenant_id,))
        # Os calados desta leitura ja sairam da conta.
        por_ler = int(cursor.fetchone()[0]) - (len(por_dar) - len(calados) - len(sem_efeito))
    texto, escritos = _mensagem([t for t, _ in blocos], por_ler)
    dados = [a for _, grupo in blocos[:escritos] for a in grupo]
    pedidos = [
        (a.order_id, por_aceitar[a.order_id])
        for a in dados
        if a.tipo == ENCOMENDA_NOVA and a.order_id is not None and a.order_id in por_aceitar
    ]
    botoes: tuple[str, ...] = ()
    lista: tuple[Mapping[str, str], ...] = ()
    if pedidos:
        botoes, lista = aprovacao_da_loja.opcoes(pedidos)
        como = aprovacao_da_loja.TEXTOS_AO_DONO["como"].format(numero=pedidos[0][1])
        texto = f"{texto}\n\n{como}"
    primeiro = dados[0]
    # Um aviso que voltou a ficar por dar depois de escrito leva outra chave: a primeira ja se gastou.
    volta = f":volta-{primeiro.supressoes}" if primeiro.supressoes else ""
    motivos: list[str] = []
    resposta = orcamento.avisar_o_dono(
        cursor,
        tenant_id,
        texto,
        chave_da_accao(primeiro.consumer, primeiro.event_id, ACCAO_AO_DONO) + volta,
        agora,
        motivos.append,
        botoes=botoes,
        lista=lista,
    )
    if resposta is None and motivos:
        motivo = MOTIVOS[motivos[0]]
        if motivo == MOTIVO_SEM_CONVERSA:
            cursor.execute(SQL_HA_DONO, (tenant_id,))
            if cursor.fetchone() is None:
                motivo = MOTIVO_SEM_CONTACTO
        _mudar(cursor, tenant_id, dados, GUARDADO, motivo)
        if suprimido is not None:
            suprimido(motivos[0])
        return DESFECHO_DO_DONO_PENDENTE, 1
    _mudar(cursor, tenant_id, dados, ENVIADO, MOTIVO_AVISADO)
    return DESFECHO_DO_DONO, len(dados)


class AvisosAoDono:
    """A `PortaDeAvisoAoDono` ligada, e o gancho de quando o dono escreve."""

    __slots__ = ("_abrir", "_relogio", "_aviso", "_metricas")

    def __init__(
        self,
        abrir: Callable[[], Any],
        *,
        metricas: MetricasDoAgr | None = None,
        aviso: Callable[[str], None] | None = None,
        relogio: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC),
    ) -> None:
        self._abrir = abrir
        self._relogio = relogio
        self._aviso = aviso or (lambda _motivo: None)
        self._metricas = metricas

    def guardar(self, *, consumidor: str, envelope: Envelope) -> None:
        """Grava o aviso por dar e fecha a transaccao, antes de o evento se consumir."""
        self._em_contexto(
            envelope.tenant_id,
            lambda cursor: registar(cursor, consumidor=consumidor, envelope=envelope),
        )

    def avisar(self, *, bd: Any, tenant_id: str, tentativa: int) -> tuple[str, int]:
        """O que esta por dar ao dono, na transaccao do consumo. Ver o `entregar`."""
        return entregar(
            bd.cursor(),
            tenant_id,
            self._relogio(),
            pode_esperar=tentativa <= ULTIMA_ESPERA,
            suprimido=self._aviso,
        )

    async def ao_dono_escrever(self, invocacao: Any) -> int:
        """O dono escreveu, e a janela dele esta aberta: sai o que ficou por dar (KAM-368)."""
        if getattr(invocacao, "persona", None) != PERSONA_DONO:
            return 0
        try:
            desfecho, quantos = await asyncio.to_thread(
                self._em_contexto,
                invocacao.tenant_id,
                lambda cursor: entregar(
                    cursor,
                    invocacao.tenant_id,
                    self._relogio(),
                    pode_esperar=False,
                    suprimido=self._aviso,
                ),
            )
        except Exception:  # noqa: BLE001 — a resposta ao dono nao se perde por um aviso
            self._aviso("avisos_ao_dono_falharam")
            return 0
        saidos = quantos if desfecho == DESFECHO_DO_DONO else 0
        if self._metricas is not None:
            for _ in range(saidos):
                self._metricas.contar(METRICA_EVT_NOTIFICACOES, desfecho)
        return saidos

    def _em_contexto(self, tenant_id: str, funcao: Callable[[Any], Any]) -> Any:
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                return funcao(cursor)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a transaccao ja acabou
                pass
