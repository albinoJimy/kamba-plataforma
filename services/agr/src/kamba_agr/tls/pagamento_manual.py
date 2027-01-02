"""O pagamento manual pelo WhatsApp: o cliente declara, o dono confirma (KAM-318).

As funcoes da base sao da revisao `0032` (KAM-054) e **sao elas que decidem**:
a `manual_declarar` so regista a declaracao e poe a cobranca em
`pendente_confirmacao`; a `manual_confirmar` corre o M-1, o M-4, o M-3 e o M-5
numa transaccao e devolve a decisao. Este modulo so as chama, com o contacto e
a mensagem do turno, e diz a decisao a quem escreveu.

    declarar(ligacao, tenant, contacto, canal_msg_id, pedido, agora)  -> Declaracao
    pendentes(ligacao, tenant, dono, agora)                           -> [Pendente]
    confirmar(ligacao, tenant, dono, pendente, canal_msg_id, valor, agora)
                                                                      -> Confirmacao

## A declaracao e a *tool* `declarar_pagamento`, e a confirmacao nao e tool

O cliente declara pela ToolLayer (os oito passos do §6.1, com o passo 4
dispensado: decisao 4 do fundador de 2026-12-07). A confirmacao do dono e a
regra deterministica da decisao 3 — a mensagem que e so um valor responde a
unica accao pendente, **sem LLM** —, e corre fora do modelo pela
`PortaDePagamentoManual`, como o envio da proposta do KAM-123 corre pela
`PortaDeOrcamento`: quem decide e a `manual_confirmar`, e nao ha argumento que
um modelo possa preencher.

## A accao do dono e uma por cobranca

A declaracao abre a `owner_actions` do tipo `confirmar_pagamento` com `ref` =
`charge_id`, na **mesma** transaccao da `manual_declarar` e do aviso ao dono: a
declaracao, a accao e o aviso nascem juntos ou nao nascem. A `UNIQUE (tenant_id,
tipo, ref)` faz da repeticao a mesma accao, e a `manual_declarar` faz da mesma
mensagem a mesma declaracao (`repetida`).

A accao fecha-se `confirmada` so quando a base decide `confirma`. Um valor que
nao bate deixa-a `pendente`, mas a `0032` devolve a cobranca a `emitida` pelo
`confirmacao_manual_rejeitada`: a proxima confirmacao espera por uma declaracao
nova do cliente, e os `pendentes` so contam as accoes cuja cobranca esta em
`pendente_confirmacao`.

## Em numerario, quem comeca e o dono (KAM-401)

Com a `KAMBA_NUMERARIO` ligada, o dono escreve «<numero do pedido> <valor>» quando recebe o
dinheiro, e a cobranca `cod` confirma-se pela `numerario_receber` da `0117`, com ou sem um
«paguei» do cliente. **O numero e obrigatorio quando o cliente nao declarou nada**: um valor
solto so responde ao que ja se perguntou ao dono. Desligada, o numerario segue o caminho da
transferencia, com o texto certo para dinheiro na mao.

## O valor que nao fecha a conta, e o «nao recebi» (KAM-403)

Com a `KAMBA_PAGAMENTOS_INCOMPLETOS`, a transferencia segue o mesmo caminho do numerario, pela
`pagamento_manual_receber`: ver o `pagamentos_incompletos.py`.

## Os textos sao os `AVISOS` do `manual.ts`

Copiados de `packages/core-ts/src/pagamentos/manual.ts` (`AVISOS`, M-9), com
acentos como la (KAM-323). **O do cliente sai sem o numero do pedido**: o
`numero_publico` tem algarismos, e o *renderer* do §9.1 recusa algarismos num
bloco `text` (o vendedor diz a frase pelo `compose`). Ao dono vai com o numero,
pela resposta do KAM-224, que nao passa pelo validador.

## O que nao se escreve em registo nenhum

Nada deste modulo escreve *logs*: o desfecho volta a quem chamou. Sem telefone:
o contacto e um `contact_id`, e o pedido o `numero_publico`.
"""

from __future__ import annotations

import asyncio
import datetime
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

from kamba_core import tenant_guard

from ..contacto_vigente import contacto_vigente
from ..contexto import PERSONA_DONO
from ..dono import accoes
from ..orcamento import regras
from . import confirmacoes_paradas, dono_novo, orcamento, resposta_no_painel
from . import pagamentos_incompletos as incompletos_
from .erros import NOT_FOUND
from .especificacoes import ErroDeBackend, Executor, Pedido, Resposta

#: O tipo da accao do dono (decisao 3 do fundador). O `CHECK` de
#: `owner_actions.tipo` abre-se a ele pela revisao `0100`.
TIPO_DA_ACCAO: Final = "confirmar_pagamento"

#: Quanto tempo a accao vale. O silencio de 24 h do F-18
#: (`JANELA_DE_SILENCIO_HORAS` do `manual.ts`): os quinze minutos do botao do
#: KAM-118 eram curtos para o dono ir a app do banco.
VALIDADE_DA_ACCAO: Final = datetime.timedelta(hours=24)

#: O `PROVIDER_MANUAL` do `manual.ts`.
PROVIDER_MANUAL: Final = "manual"
#: O `metodo` de uma cobranca em numerario (`services/pay/src/emissao.ts`).
METODO_EM_NUMERARIO: Final = "cod"

#: Os `AVISOS` do `manual.ts` (M-9), copiados a letra.
AO_CLIENTE: Final = (
    "O pagamento do pedido {numero_publico} é confirmado pela loja, não pela "
    "KAMBÁ. Um comprovativo enviado por mensagem não confirma pagamento."
)
AO_DONO: Final = (
    "O cliente declara ter pago o pedido {numero_publico}. Confirme na SUA "
    "app do banco antes de responder: uma imagem de comprovativo não é prova."
)
DESAFIO: Final = "Escreva o valor que viu na sua app do banco, em kwanzas."
#: KAM-402, *proposta*. O dono ve o ficheiro no painel, e continua a confirmar pelo banco.
HA_COMPROVATIVO: Final = (
    "O cliente enviou um comprovativo. Pode vê-lo no painel, na página deste pagamento, "
    "mas confirme sempre pela app do banco."
)
#: KAM-507, *proposta*. A loja sem a pagina do pagamento no painel nao tem onde o ver.
HA_COMPROVATIVO_SEM_PAINEL: Final = (
    "O cliente enviou um comprovativo. Não é prova: confirme sempre pela app do banco."
)
#: KAM-401, *proposta*. Em numerario nao ha app do banco: o dono tem o dinheiro, ou nao tem.
AO_DONO_EM_NUMERARIO: Final = (
    "O cliente diz que já pagou o pedido {numero_publico} em numerário. Confirme "
    "só se a loja já tem o dinheiro."
)
DESAFIO_EM_NUMERARIO: Final = "Escreva o valor que recebeu, em kwanzas."
SEGUNDA: Final = (
    "O pedido {numero_publico} precisa de uma segunda aprovação de outro "
    "confirmador da loja."
)
RETIDO: Final = (
    "O pedido {numero_publico} ficou retido para verificação da KAMBÁ. "
    "Nenhuma acção é necessária da sua parte."
)

#: KAM-401, *proposta*. O dinheiro ja esta na loja e passou um limite: e o dono que volta a
#: escrever, e nao ha ninguem do lado de ca a verificar.
RETIDO_EM_NUMERARIO: Final = (
    "O pagamento do pedido {numero_publico} ainda não ficou confirmado: passou o "
    "limite de confirmações da loja. Guarde o dinheiro e escreva outra vez amanhã o "
    "número do pedido e o valor."
)

#: O `AO_CLIENTE` sem o numero (ver o cabecalho) e **com a ordem trocada**: a
#: forma a letra sem o numero («O pagamento do seu pedido e confirmado») cai
#: no `PROMESSA_PAGO` da guarda de saida (`pagamento` a menos de 20 caracteres
#: de `confirmado`) e o turno saia pelo `safe_reply`. O sentido e o mesmo.
AO_CLIENTE_SEM_NUMERO: Final = (
    "Quem confirma o pagamento do seu pedido é a loja, não a KAMBÁ. "
    "Um comprovativo enviado por mensagem não confirma pagamento."
)

#: A forma de um `numero_publico` (`CLASSE_DO_NUMERO` da revisao `0030`).
NUMERO_PUBLICO: Final = re.compile(r"[0-9A-HJKMNP-TV-Z]{1,8}")

# Os desfechos da declaracao. Lista **fechada**: o grafo escolhe a frase.
DECLARADO: Final = "declarado"
JA_DECLARADO: Final = "ja_declarado"
QUAL_PEDIDO: Final = "qual_pedido"
#: O numero dado e de um pedido **do proprio contacto** ja pago (so com a flag).
JA_PAGO: Final = "ja_pago"
#: O pedido fechou por prazo antes do «paguei» (KAM-401, so com a `KAMBA_NUMERARIO`).
FORA_DO_PRAZO: Final = "fora_do_prazo"
#: O `orders_mirror.estado` em que o numero dado responde `ja_pago`.
ESTADO_PAGO: Final = "paga"

#: O detalhe do `NOT_FOUND` quando o contacto nao tem cobranca manual a espera.
SEM_COBRANCA_MANUAL: Final = "sem_cobranca_manual"
#: O detalhe do `NOT_FOUND` numa loja sem dono: ninguem confirmaria pelo canal.
SEM_DONO: Final = "sem_dono"
#: KAM-368: o `error_code` do registo quando avisos retidos saem com o dono a voltar.
AVISO_ENTREGUE_QUANDO_VOLTA: Final = "aviso_ao_dono_entregue_quando_volta"
#: KAM-368, achado 2 da revisao: a entrega falhou, e os avisos continuam retidos.
AVISO_ENTREGA_FALHOU: Final = "aviso_ao_dono_entrega_falhou"
#: KAM-525: o pagamento ficou decidido no painel, e a conversa nao o pode dizer.
AVISO_DO_PAINEL_FALHOU: Final = "aviso_ao_dono_do_painel_falhou"

# ------------------------------------------------------------------- o SQL
#
# Em constantes de modulo, pela razao do `dono/accoes.py`: a suite de base
# importa-as e corre **estas**.

#: KAM-535. Um pedido acabado de fazer: a cobranca ja nasceu, e o COM ainda nao passou a encomenda a
#: `aguarda_pagamento`. Sem cobranca nao conta: esse espera pela loja, e pode esperar horas. Passados
#: dez minutos (*proposta*) tambem nao: ficou preso, e fazia perguntar para sempre.
A_NASCER: Final = (
    "(c.estado IN ('iniciada', 'emitida') AND o.estado = 'criada' "
    "AND c.criado_at > now() - interval '10 minutes')"
)
#: As cobrancas manuais do contacto a espera de pagamento. A `emitida` espera a
#: declaracao; a `pendente_confirmacao` ja a teve. As que estao a nascer vem na mesma leitura: em
#: duas, a encomenda mudava de estado entre elas e nao aparecia em nenhuma.
SQL_COBRANCAS_DO_CONTACTO: Final = (
    f"SELECT c.id, o.numero_publico, c.estado, c.metodo, {A_NASCER} FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s "
    "AND ((c.estado IN ('emitida', 'pendente_confirmacao') "
    f"AND o.estado IN ('aguarda_pagamento', 'pendente_confirmacao')) OR {A_NASCER}) "
    "ORDER BY c.criado_at DESC, c.id LIMIT 10"
)

#: `SQL_MANUAL_DECLARAR` do `manual.ts`, com os parametros do driver da casa.
SQL_MANUAL_DECLARAR: Final = (
    "SELECT confirmacao_id, event_id, estado_novo, repetida "
    "FROM platform.manual_declarar("
    "p_charge_id => %s::uuid, p_actor_contact_id => %s::uuid, "
    "p_canal_msg_id => %s::text, p_evidencia_ref => %s::text)"
)

#: KAM-401. O pedido que fechou por prazo, se for a isso que o «paguei» se refere: o do numero
#: dado, ou o ultimo, **e so quando nao ha outro a espera de pagamento**. Sete dias, *proposta*.
SQL_FORA_DO_PRAZO: Final = (
    "SELECT o.id, o.numero_publico FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s "
    "AND c.estado = 'expirada' AND o.estado IN ('aguarda_pagamento', 'expirada') "
    "AND c.valid_until > %s AND (o.numero_publico = %s OR (%s::text IS NULL AND NOT EXISTS ("
    "SELECT 1 FROM platform.orders_mirror a JOIN platform.payment_charges v "
    "ON v.tenant_id = a.tenant_id AND v.order_id = a.id WHERE a.tenant_id = o.tenant_id "
    f"AND {contacto_vigente('a')} = {contacto_vigente('o')} AND a.estado IN ('criada', 'aguarda_pagamento') "
    "AND v.estado NOT IN ('expirada', 'cancelada')))) "
    "ORDER BY c.valid_until DESC LIMIT 1"
)
DIAS_FORA_DO_PRAZO: Final = datetime.timedelta(days=7)

#: KAM-584. Os pedidos que fecharam por prazo e que um «ja paguei» **sem numero** pode querer dizer, ao lado
#: dos que estao por pagar: os que fecharam depois de um destes nascer. Quem fez outro pedido ja com o
#: primeiro fechado fala do novo. Um pedido com outra cobranca viva nao fechou.
SQL_EXPIRADOS_DO_CONTACTO: Final = (
    "SELECT o.id, o.numero_publico FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s "
    "AND c.estado = 'expirada' AND o.estado IN ('aguarda_pagamento', 'expirada') AND c.valid_until > %s "
    "AND NOT EXISTS (SELECT 1 FROM platform.payment_charges v WHERE v.tenant_id = c.tenant_id "
    "AND v.order_id = c.order_id AND v.estado NOT IN ('expirada', 'cancelada')) "
    "AND (%s::uuid[] IS NULL OR EXISTS (SELECT 1 FROM platform.payment_charges n "
    "WHERE n.tenant_id = c.tenant_id AND n.id = ANY(%s::uuid[]) AND n.criado_at < c.valid_until)) "
    "GROUP BY o.id, o.numero_publico ORDER BY max(c.valid_until) DESC, o.id LIMIT 5"
)

#: O estado de um pedido do contacto, pelo `numero_publico`. Filtra-se pelo
#: contacto da encomenda: o numero de outro cliente nao revela nada desse pedido.
SQL_PEDIDO_DO_CONTACTO: Final = (
    "SELECT o.estado FROM platform.orders_mirror o "
    f"WHERE o.tenant_id = %s AND {contacto_vigente('o')} = %s AND o.numero_publico = %s "
    "LIMIT 1"
)

#: A declaracao em vigor de uma cobranca `pendente_confirmacao`: o id dela faz
#: a chave do aviso ao dono, e o reaviso precisa da mesma.
SQL_DECLARACAO_DA_COBRANCA: Final = (
    "SELECT m.id FROM platform.manual_confirmations m "
    "JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id "
    "WHERE m.tenant_id = %s AND m.charge_id = %s AND m.fase = 'declaracao_cliente' "
    # Achado A1 da revisao: o dono pode ter fechado a ronda desde a leitura.
    "AND c.estado = 'pendente_confirmacao' "
    "ORDER BY m.criado_at DESC, m.id DESC LIMIT 1"
)

#: KAM-402. O cliente ja mandou um ficheiro para esta cobranca.
SQL_HA_COMPROVATIVO: Final = (
    "SELECT 1 FROM platform.manual_confirmations "
    "WHERE tenant_id = %s AND charge_id = %s AND fase = 'comprovativo_cliente' LIMIT 1"
)

#: `SQL_MANUAL_CONFIRMAR` do `manual.ts`, com os parametros do driver da casa.
SQL_MANUAL_CONFIRMAR: Final = (
    "SELECT confirmacao_id, event_id, estado_novo, decisao, motivo, valor_bate, "
    "sinal_id, repetida "
    "FROM platform.manual_confirmar("
    "p_charge_id => %s::uuid, p_actor_contact_id => %s::uuid, "
    "p_canal_msg_id => %s::text, p_valor_declarado_minor => %s::bigint)"
)

#: KAM-401. A mesma forma, sobre a `numerario_receber` da `0117`.
SQL_NUMERARIO_RECEBER: Final = SQL_MANUAL_CONFIRMAR.replace(
    "platform.manual_confirmar(", "platform.numerario_receber("
)

#: KAM-403. A mesma forma, para as duas contas, com a parte e o que chega a mais.
SQL_PAGAMENTO_RECEBER: Final = SQL_MANUAL_CONFIRMAR.replace(
    "platform.manual_confirmar(", "platform.pagamento_manual_receber("
)

#: KAM-497. O que espera pela loja e de quem e dono **agora**, e nao de quem o era quando o cliente disse que
#: pagou: a accao guarda o contacto antigo, e o numero novo nao via nada.
_DO_DONO_VIGENTE: Final = (
    "EXISTS (SELECT 1 FROM platform.contacts k WHERE k.tenant_id = a.tenant_id AND k.contact_id = %s "
    "AND k.papel = 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL)"
)

#: KAM-401. A cobranca em numerario de um pedido da loja, pelo numero que o dono escreveu: a
#: ultima tentativa, e a accao dele se o cliente ja disse que pagou. As tres do fim sao do
#: KAM-403: a que expirou ainda se confirma durante uma semana, se nada se recebeu dela.
SQL_NUMERARIO_DO_PEDIDO: Final = (
    "SELECT c.id, o.numero_publico, c.metodo, c.estado, o.estado, a.action_id, "
    "c.provider, c.valid_until, "
    "(SELECT s.recebido_minor FROM platform.cobranca_situacao(c.id) s), a.contact_id "
    "FROM platform.orders_mirror o "
    "JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
    "LEFT JOIN platform.owner_actions a ON a.tenant_id = c.tenant_id AND a.ref = c.id::text "
    f"AND a.tipo = %s AND {_DO_DONO_VIGENTE} AND a.estado = 'pendente' "
    "WHERE o.tenant_id = %s AND o.numero_publico = %s "
    "ORDER BY c.tentativa DESC LIMIT 1"
)

#: Fora destes, a encomenda ja se pagou.
_POR_PAGAR_OU_FECHADA: Final = ("criada", "aguarda_pagamento", "pendente_confirmacao", "expirada", "cancelada")

#: O dono do tenant, a quem a accao pertence. Um so: a `definir_dono` da `0070`.
SQL_DONO_DO_TENANT: Final = (
    "SELECT contact_id FROM platform.contacts "
    "WHERE tenant_id = %s AND papel = 'dono' "
    "AND erased_at IS NULL AND merged_into IS NULL LIMIT 1"
)

#: A cobranca espera a resposta da loja. Com a flag do KAM-403, tambem a que voltou a por pagar
#: porque ela nao respondeu: o dono atrasado responde na mesma, e o aviso retido ainda sai.
_A_ESPERA_DA_LOJA: Final = (
    "(c.estado = 'pendente_confirmacao' OR (%s AND c.estado = 'emitida' AND "
    "(SELECT s.situacao FROM platform.cobranca_situacao(c.id) s) = 'sem_resposta'))"
)

#: As accoes `confirmar_pagamento` pendentes deste dono, so com a cobranca a
#: espera de confirmacao. Lidas por ordem de criacao. **Sem o prazo da accao**
#: (achado 2 da revisao adversarial): quem decide e o estado da cobranca, e um
#: dono que responde depois das 24 h ainda confirma um cliente que ja pagou.
SQL_PENDENTES: Final = (
    "SELECT a.action_id, c.id, o.numero_publico, c.metodo, a.contact_id FROM platform.owner_actions a "
    "JOIN platform.payment_charges c ON c.tenant_id = a.tenant_id AND a.ref = c.id::text "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE a.tenant_id = %s AND {_DO_DONO_VIGENTE} AND a.tipo = %s "
    "AND a.estado = 'pendente' "
    f"AND {_A_ESPERA_DA_LOJA} "
    "ORDER BY a.criado_at, a.action_id LIMIT %s"
)

#: KAM-368 (via b do fundador, 2026-12-20): as cobrancas a espera deste dono,
#: cada uma com a declaracao em vigor, cujo id faz a chave do aviso dela. As
#: mesmas accoes do `SQL_PENDENTES`, sem o prazo pela mesma razao. O ultimo: o aviso ja saiu, mas ao dono
#: anterior (KAM-497).
SQL_AVISOS_DO_DONO: Final = (
    "SELECT c.id, d.id, o.numero_publico, c.metodo, EXISTS (SELECT 1 FROM platform.agent_replies r "
    "WHERE r.tenant_id = c.tenant_id AND r.contact_id <> %s "
    "AND r.chave = 'pagamento:' || c.id::text || ':' || d.id::text || ':aviso_ao_dono') "
    "FROM platform.owner_actions a "
    "JOIN platform.payment_charges c ON c.tenant_id = a.tenant_id AND a.ref = c.id::text "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "JOIN LATERAL (SELECT m.id FROM platform.manual_confirmations m "
    "WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id "
    "AND m.fase = 'declaracao_cliente' "
    "ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) d ON true "
    f"WHERE a.tenant_id = %s AND {_DO_DONO_VIGENTE} AND a.tipo = %s "
    "AND a.estado = 'pendente' "
    f"AND {_A_ESPERA_DA_LOJA} "
    "ORDER BY a.criado_at, a.action_id LIMIT %s"
)

#: KAM-361. A loja cobra pela manual? A **mesma regra** do `emitirReferencia` do
#: `services/pay/src/emissao.ts`: sem conta do facilitador que ocupe
#: (`ESTADOS_QUE_OCUPAM`) nem suspensa, e com uma conta `manual` que ocupe. Serve
#: so para escolher a frase do pedido registado; quem emite continua a ser o `pay`.
SQL_LOJA_COBRA_PELA_MANUAL: Final = (
    # KAM-400: com o meio escolhido pelo cliente, so a `suspenso` tira a manual.
    "SELECT NOT EXISTS (SELECT 1 FROM platform.payment_accounts "
    "WHERE tenant_id = %s AND provider = 'proxypay_rps' "
    "AND (estado = 'suspenso' OR (NOT %s AND estado IN ('ativo', 'teste_sandbox_ok')))) "
    "AND EXISTS (SELECT 1 FROM platform.payment_accounts "
    "WHERE tenant_id = %s AND provider = 'manual' "
    # KAM-595: a conta de uma loja nova nasce vazia, e o `pay` nao cobra por ela uma transferencia.
    "AND estado IN ('ativo', 'teste_sandbox_ok') AND (%s OR com_instrucoes)) "
    # Os dois tectos do `emitirManual` (KAM-318): sem nivel de confianca, acima
    # dele ou acima do M-2, o `pay` recusa e nao ha instrucoes a anunciar.
    "AND EXISTS (SELECT 1 FROM platform.trust_level "
    # KAM-676: com o limite do dinheiro por entregar ligado, quem paga em dinheiro so leva o M-2.
    "WHERE tenant_id = %s AND (%s <= tecto_pedido_minor OR (%s AND por_entregar_max_minor IS NOT NULL))) "
    "AND COALESCE(%s <= platform.ten_tecto(%s::uuid, 'manual_max_minor'), false)"
)


class PagamentoManualRecusadoError(ValueError):
    """A declaracao nao se faz. O `codigo` e o detalhe, sem valores."""

    def __init__(self, codigo: str) -> None:
        super().__init__(codigo)
        self.codigo = codigo


@dataclass(frozen=True, slots=True)
class FechadoPorPrazo:
    """Um pedido que ninguem pagou a tempo: o que a lista do «qual pedido?» precisa dele."""

    order_id: str
    numero_publico: str


@dataclass(frozen=True, slots=True)
class Declaracao:
    """O desfecho da declaracao. `numero_publico` e `None` num `qual_pedido`."""

    desfecho: str
    numero_publico: str | None = None
    action_id: str | None = None
    #: So num `fora_do_prazo`: o pedido que fechou.
    order_id: str | None = None
    #: O pedido paga-se em numerario, e nao ha comprovativo a pedir (KAM-402).
    numerario: bool = False
    #: So num `qual_pedido`: os numeros dos pedidos ainda a nascer, para a lista os trazer (KAM-535).
    a_nascer: tuple[str, ...] = ()
    #: So num `qual_pedido`: os que fecharam por prazo e tambem podem ser o que se pagou (KAM-584).
    fora_do_prazo: tuple[FechadoPorPrazo, ...] = ()


@dataclass(frozen=True, slots=True)
class Pendente:
    """Uma `confirmar_pagamento` pendente: a accao, a cobranca e o pedido.

    KAM-401: em numerario o dono confirma tambem o que ninguem lhe perguntou, e nesse caso nao
    ha accao nenhuma.
    """

    action_id: str | None
    charge_id: str
    numero_publico: str
    numerario: bool = False
    #: De quem e a accao, que pode ser o dono anterior (KAM-497): fecha-se em nome dele.
    accao_de: str | None = None


@dataclass(frozen=True, slots=True)
class NumerarioDoPedido:
    """Um pedido em numerario (KAM-401): o que ha para confirmar, ou porque ja nao ha."""

    numero_publico: str
    pendente: Pendente | None
    pago: bool = False
    #: O pedido pagou-se por outra cobranca (KAM-555): este dinheiro e a mais.
    por_outra: bool = False


@dataclass(frozen=True, slots=True)
class Confirmacao:
    """O que a `manual_confirmar` decidiu. `motivo` e `None` num `confirma`."""

    decisao: str
    motivo: str | None
    numero_publico: str
    repetida: bool = False
    #: Decidiu a `numerario_receber`: um valor errado corrige-se com outra mensagem do dono.
    numerario: bool = False
    #: KAM-433: num `exige_segunda`, o que aconteceu ao pedido a outra pessoa.
    segunda: str | None = None
    #: KAM-403: decidiu a `pagamento_manual_receber`, e o estado em que a cobranca ficou.
    incompletos: bool = False
    estado: str | None = None
    #: KAM-645: numa `parcial`, o que se registou com esta mensagem e o que ja se recebeu ao todo.
    parte: tuple[int, int] | None = None


def _texto(valor: Any) -> str:
    return str(valor).lower() if valor is not None else ""


# --------------------------------------------------------------- declarar


def declarar(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    canal_msg_id: str,
    pedido: str | None,
    agora: datetime.datetime,
    *,
    escolher_por_declarar: bool = False,
    com_prazo: bool = False,
    incompletos: bool = False,
    suprimido: Callable[[str], None] | None = None,
) -> Declaracao:
    """O `declarar_no_cursor`, numa transaccao propria."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        return declarar_no_cursor(
            cursor, tenant_id, contact_id, canal_msg_id, pedido, agora,
            escolher_por_declarar=escolher_por_declarar, com_prazo=com_prazo,
            incompletos=incompletos, suprimido=suprimido,
        )


def declarar_no_cursor(
    cursor: Any,
    tenant_id: str,
    contact_id: str,
    canal_msg_id: str,
    pedido: str | None,
    agora: datetime.datetime,
    *,
    escolher_por_declarar: bool = False,
    com_prazo: bool = False,
    incompletos: bool = False,
    suprimido: Callable[[str], None] | None = None,
    cobranca: str | None = None,
) -> Declaracao:
    """A declaracao «paguei» do cliente, a accao do dono e o aviso, numa transaccao.

    Escolhe a cobranca manual do contacto: a do `pedido` quando ele casa um
    `numero_publico` dos candidatos, senao a unica; com duas ou mais e nenhum
    pedido que case, devolve `qual_pedido` e nada se escreve. Sem nenhuma levanta
    `sem_cobranca_manual`.

    Com `escolher_por_declarar` (a flag `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO`, emenda ao
    KAM-318), sem `pedido` **a unica `emitida`** e a escolhida: uma ja
    em `pendente_confirmacao` nao espera declaracao, e contava como segunda
    candidata (o «paguei» de 2026-12-16 em `staging`). So pergunta qual com duas
    ou mais `emitida`; sem nenhuma, a mais recente da `ja_declarado`. Um `pedido`
    que nao casa nao entra nesta escolha.

    Uma cobranca ja em `pendente_confirmacao` nao vai outra vez a
    `manual_declarar` (nao ha aresta dela para si propria): devolve
    `ja_declarado`, e a accao do dono continua a que esta.
    Com a flag, um `pedido` que nao casa nenhuma candidata e e de um pedido
    **do proprio contacto** ja pago devolve `ja_pago`, e nada se escreve.

    Com a flag, pede outra vez o aviso ao dono com a chave da declaracao: sai
    se se tinha perdido com a janela fechada, e nao se repete se ja saiu.

    Com `com_prazo` (a flag `KAMBA_NUMERARIO`), o pedido que ja fechou por prazo devolve
    `fora_do_prazo`: quem pagou e o disse tarde ouve isso, e nao «nao tem nenhum pedido».

    Com `cobranca` (o toque em «Já paguei», KAM-402) declara-se essa e nenhuma outra; se ja nao
    esta a espera, levanta `sem_cobranca_manual`.

    Sem numero, um pedido que fechou por prazo **ao lado** de um por pagar tambem pode ser o que se
    pagou: devolve `qual_pedido` com ele em `fora_do_prazo`, e nada se declara (KAM-584). O aviso do
    prazo manda escrever «ja paguei», e declarava-se o outro.

    Com outro pedido ainda a nascer (`A_NASCER`, KAM-535), quem nao diz qual e perguntado: a unica
    candidata pode nao ser a que o cliente pagou. O que esta a nascer nunca se declara.
    """
    cursor.execute(SQL_COBRANCAS_DO_CONTACTO, (tenant_id, contact_id, PROVIDER_MANUAL))
    lidas = cursor.fetchall()
    candidatos = [
        (_texto(c), str(n), e, m == METODO_EM_NUMERARIO) for c, n, e, m, nasce in lidas if not nasce
    ]
    a_nascer = tuple(str(linha[1]) for linha in lidas if linha[4] and cobranca is None)
    if cobranca is not None:
        candidatos = [c for c in candidatos if c[0] == cobranca]
    escolhidos = [c for c in candidatos if pedido and c[1] == pedido.upper()]
    if com_prazo and not escolhidos and (pedido or not candidatos):
        do_prazo = pedido.upper() if pedido else None
        cursor.execute(
            SQL_FORA_DO_PRAZO,
            (
                tenant_id, contact_id, PROVIDER_MANUAL, agora - DIAS_FORA_DO_PRAZO,
                do_prazo, do_prazo,
            ),
        )
        fechado = cursor.fetchone()
        if fechado is not None and not pedido and len(fora := _expirados(cursor, tenant_id, contact_id, None, agora)) > 1:
            return Declaracao(QUAL_PEDIDO, fora_do_prazo=fora)
        if fechado is not None:
            return Declaracao(FORA_DO_PRAZO, str(fechado[1]), order_id=_texto(fechado[0]))
    if not candidatos:
        raise PagamentoManualRecusadoError(SEM_COBRANCA_MANUAL)
    if com_prazo and not pedido and cobranca is None:
        fora = _expirados(cursor, tenant_id, contact_id, [c[0] for c in candidatos], agora)
        if fora:
            return Declaracao(QUAL_PEDIDO, a_nascer=a_nascer, fora_do_prazo=fora)
    if not pedido and a_nascer:
        return Declaracao(QUAL_PEDIDO, a_nascer=a_nascer)
    if not escolhidos and escolher_por_declarar and not pedido:
        # So **sem** `pedido` (achado 1 da revisao): um numero que nao casa
        # nao escolhe por si a outra `emitida` — era declarar o pedido que o
        # cliente nao nomeou. Cai na regra de sempre.
        emitidas = [c for c in candidatos if c[2] == "emitida"]
        # Sem `emitida`, todas ja foram declaradas: a primeira (a mais
        # recente, pelo `ORDER BY`) responde `ja_declarado`.
        escolhidos = emitidas or candidatos[:1]
    if not escolhidos and pedido and escolher_por_declarar:
        # O numero de um pedido pago nao e candidato: sem isto voltava o
        # «qual pedido?», ou, com uma so candidata, declarava-se essa. Um
        # pedido do contacto noutro estado (ja entregue, por exemplo) tambem
        # nao declara a outra: pergunta-se (A2 da revisao adversarial).
        cursor.execute(SQL_PEDIDO_DO_CONTACTO, (tenant_id, contact_id, pedido.upper()))
        do_contacto = cursor.fetchone()
        if do_contacto is not None:
            if do_contacto[0] == ESTADO_PAGO:
                return Declaracao(JA_PAGO, pedido.upper())
            return Declaracao(QUAL_PEDIDO, a_nascer=a_nascer)
    if not escolhidos and len(candidatos) == 1 and not a_nascer:
        escolhidos = candidatos
    if len(escolhidos) != 1:
        return Declaracao(QUAL_PEDIDO, a_nascer=a_nascer)
    charge_id, numero, estado, numerario = escolhidos[0]
    dono = _dono(cursor, tenant_id)
    if not dono:
        # Achado 7 da revisao adversarial: sem dono ninguem confirma pelo
        # canal, e a cobranca ficava presa em `pendente_confirmacao`.
        raise PagamentoManualRecusadoError(SEM_DONO)
    action_id = _abrir_accao(cursor, tenant_id, dono, charge_id, agora)
    if estado == "pendente_confirmacao":
        if escolher_por_declarar:
            # O aviso da declaracao perde-se com a janela do dono fechada
            # (o `avisar_o_dono` nao usa *template*): o «paguei» repetido
            # pede-o outra vez, com a **mesma** chave, e o `ON CONFLICT` da
            # `agent_replies` nao repete um aviso que ja saiu (emenda de 17-12 ao KAM-318).
            cursor.execute(SQL_DECLARACAO_DA_COBRANCA, (tenant_id, charge_id))
            declarada = cursor.fetchone()
            if declarada is not None:
                _avisar(
                    cursor, tenant_id, charge_id, declarada[0], numero, agora, suprimido,
                    numerario=numerario, incompletos=incompletos,
                )
        return Declaracao(JA_DECLARADO, numero, action_id, numerario=numerario)
    cursor.execute(SQL_MANUAL_DECLARAR, (charge_id, contact_id, canal_msg_id, None))
    confirmacao_id, _evento, _estado_novo, repetida = cursor.fetchone()
    if repetida:
        return Declaracao(JA_DECLARADO, numero, action_id, numerario=numerario)
    _avisar(
        cursor, tenant_id, charge_id, confirmacao_id, numero, agora, suprimido,
        numerario=numerario, incompletos=incompletos,
    )
    return Declaracao(DECLARADO, numero, action_id, numerario=numerario)


def _expirados(
    cursor: Any, tenant_id: str, contact_id: str, por_pagar: list[str] | None, agora: datetime.datetime
) -> tuple[FechadoPorPrazo, ...]:
    cursor.execute(
        SQL_EXPIRADOS_DO_CONTACTO,
        (tenant_id, contact_id, PROVIDER_MANUAL, agora - DIAS_FORA_DO_PRAZO, por_pagar, por_pagar),
    )
    return tuple(FechadoPorPrazo(_texto(o), str(n)) for o, n in cursor.fetchall())


def _avisar(
    cursor: Any,
    tenant_id: str,
    charge_id: str,
    confirmacao_id: Any,
    numero: str,
    agora: datetime.datetime,
    suprimido: Callable[[str], None] | None = None,
    *,
    numerario: bool = False,
    incompletos: bool = False,
    para: str | None = None,
) -> str | None:
    """O aviso ao dono de uma declaracao, com a chave dela: a mesma no reaviso.

    Devolve o `reply_id`, ou `None` se nao saiu ou se ja tinha saido (o
    `ON CONFLICT` da `agent_replies`).

    Com as confirmacoes da loja paradas (KAM-495) nao sai: sai com a mesma chave quando o dono
    escrever depois de levantadas. O mesmo com um dono que ainda nao confirma (KAM-497).

    `para`: o dono novo, quando o aviso ja saiu ao anterior. Sem isso a chave estava gasta.
    """
    if confirmacoes_paradas.paradas(cursor):
        if suprimido is not None:
            suprimido("confirmacoes_paradas")
        return None
    if dono_novo.em_espera(cursor, tenant_id) is not None:
        if suprimido is not None:
            suprimido(dono_novo.MOTIVO)
        return None
    from . import pagamento_no_painel  # importa este modulo

    cursor.execute(SQL_HA_COMPROVATIVO, (tenant_id, charge_id))
    com_comprovativo = cursor.fetchone() is not None
    ha_comprovativo = HA_COMPROVATIVO if pagamento_no_painel.ligado() else HA_COMPROVATIVO_SEM_PAINEL
    aviso, desafio = (
        (AO_DONO_EM_NUMERARIO, DESAFIO_EM_NUMERARIO) if numerario else (AO_DONO, DESAFIO)
    )
    return orcamento.avisar_o_dono(
        cursor,
        tenant_id,
        "\n".join(
            (aviso.format(numero_publico=numero), desafio)
            + ((ha_comprovativo,) if com_comprovativo else ())
            + ((incompletos_.SE_NAO_RECEBEU.format(numero_publico=numero),) if incompletos else ())
        ),
        f"pagamento:{charge_id}:{_texto(confirmacao_id)}:aviso_ao_dono" + (f":{para}" if para else ""),
        agora,
        suprimido,
    )


def entregar_avisos(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    agora: datetime.datetime,
    limite: int = 10,
    suprimido: Callable[[str], None] | None = None,
    incompletos: bool = False,
) -> int:
    """Os avisos de pagamento que a janela fechada reteve, quando o dono escreve (KAM-368).

    A via (b) do fundador (2026-12-20). A mensagem do dono acabou de lhe abrir a
    janela (o CHR empurra o `window_expires_at` antes de entregar ao AGR), e cada
    cobranca a espera dele pede o aviso **com a chave de sempre**: um aviso que
    ja saiu fica no `ON CONFLICT` da `agent_replies` e nao se repete. So os de
    pagamento: o do pedido de orcamento continua so com a janela aberta (KAM-226,
    criterio 4). Devolve quantos sairam agora.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(
            SQL_AVISOS_DO_DONO,
            (contact_id, tenant_id, contact_id, TIPO_DA_ACCAO, incompletos, limite),
        )
        linhas = cursor.fetchall()
        return sum(
            _avisar(
                cursor, tenant_id, _texto(c), d, str(n), agora, suprimido,
                numerario=m == METODO_EM_NUMERARIO, incompletos=incompletos,
                para=_texto(contact_id) if ao_anterior else None,
            )
            is not None
            for c, d, n, m, ao_anterior in linhas
        )


def _dono(cursor: Any, tenant_id: str) -> str | None:
    cursor.execute(SQL_DONO_DO_TENANT, (tenant_id,))
    linha = cursor.fetchone()
    return _texto(linha[0]) if linha is not None else None


def _abrir_accao(
    cursor: Any, tenant_id: str, dono: str, charge_id: str, agora: datetime.datetime
) -> str:
    """A accao do dono, ou a que ja existe para esta cobranca (as cadeias do `propor`).

    Nao e o `accoes.propor`, que abre transaccao propria: aqui a accao vai na da
    declaracao.
    """
    cursor.execute(
        accoes.SQL_PROPOR,
        (tenant_id, dono, TIPO_DA_ACCAO, charge_id, agora + VALIDADE_DA_ACCAO),
    )
    linha = cursor.fetchone()
    if linha is None:
        # shortcut: a `ref` e o `charge_id`, pelo que uma segunda ronda de
        # declaracao depois de a accao expirar (24 h) ou de se confirmar reusa a
        # accao velha, e o dono nao a ve pendente. Revê-se com o F-18 por relogio
        # (fora do ambito do KAM-318), que e quem abre a segunda ronda.
        cursor.execute(accoes.SQL_ACCAO_DA_REF, (tenant_id, TIPO_DA_ACCAO, charge_id))
        linha = cursor.fetchone()
    return _texto(linha[0])


# --------------------------------------------------------------- confirmar


def pendentes(
    ligacao: Any, tenant_id: str, contact_id: str, agora: datetime.datetime, limite: int = 10,
    incompletos: bool = False,
) -> list[Pendente]:
    """As `confirmar_pagamento` deste dono que se podem confirmar agora."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        del agora  # a assinatura fica: o prazo deixou de contar (achado 2)
        cursor.execute(SQL_PENDENTES, (tenant_id, contact_id, TIPO_DA_ACCAO, incompletos, limite))
        linhas = cursor.fetchall()
    return [
        Pendente(_texto(a), _texto(c), str(n), m == METODO_EM_NUMERARIO, _texto(k))
        for a, c, n, m, k in linhas
    ]


def numerario_do_pedido(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    numero_publico: str,
    agora: datetime.datetime | None = None,
    incompletos: bool = False,
) -> NumerarioDoPedido | None:
    """A cobranca em numerario deste pedido da loja, ou `None` se nao se paga em numerario.

    Com `incompletos` (KAM-403), a de qualquer meio da conta manual, e tambem a que expirou ha
    menos de uma semana sem nada recebido: quem pagou a tempo e so agora foi visto.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(
            SQL_NUMERARIO_DO_PEDIDO,
            (TIPO_DA_ACCAO, contact_id, tenant_id, numero_publico.upper()),
        )
        linha = cursor.fetchone()
    if linha is None:
        return None
    charge_id, numero, metodo, cobranca, encomenda, action_id, provider, prazo, recebido, de = linha
    numerario = metodo == METODO_EM_NUMERARIO
    if not numerario and not (incompletos and provider == PROVIDER_MANUAL):
        return None
    if cobranca == "paga":
        return NumerarioDoPedido(str(numero), None, pago=True)
    if encomenda not in _POR_PAGAR_OU_FECHADA:
        return NumerarioDoPedido(str(numero), None, pago=True, por_outra=True)
    aberta = (
        cobranca in ("emitida", "pendente_confirmacao")
        and encomenda in ("aguarda_pagamento", "pendente_confirmacao")
    )
    tardia = (
        incompletos
        and agora is not None
        and cobranca == "expirada"
        and encomenda in ("aguarda_pagamento", "expirada")
        and prazo > agora - DIAS_FORA_DO_PRAZO
        and not recebido
    )
    if not aberta and not tardia:
        return NumerarioDoPedido(str(numero), None)
    return NumerarioDoPedido(
        str(numero),
        Pendente(
            _texto(action_id) or None, _texto(charge_id), str(numero), numerario, _texto(de) or None
        ),
    )


def cobra_pela_manual(
    ligacao: Any, tenant_id: str, total_minor: int, escolhida: bool = False, numerario: bool = False
) -> bool:
    """`True` se o `pay` vai emitir a cobranca manual desta encomenda (KAM-361).

    `escolhida`: o cliente escolheu um meio da conta manual (KAM-400), e a do facilitador nao ganha.
    `numerario`: paga-se em dinheiro, e nao faltam instrucoes.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(
            SQL_LOJA_COBRA_PELA_MANUAL,
            (tenant_id, escolhida, tenant_id, numerario, tenant_id, total_minor, numerario, total_minor, tenant_id),
        )
        linha = cursor.fetchone()
    return bool(linha and linha[0])


def confirmar(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    pendente: Pendente,
    canal_msg_id: str,
    valor_minor: int,
    agora: datetime.datetime,
    *,
    numerario_ligado: bool = False,
    incompletos: bool = False,
) -> Confirmacao:
    """Chama a `manual_confirmar`, e fecha a accao so num `confirma`.

    Com `numerario_ligado` (KAM-401), uma cobranca em numerario vai a `numerario_receber`.

    **A base decide**: este codigo nao compara o valor nem sabe quem confirma.
    O fecho da accao e o *compare-and-set* do `dono/accoes.py` (pendente, no
    prazo, do mesmo contacto), na mesma transaccao. Uma confirmacao depois do
    prazo continua a valer, e a accao fecha `expirada` em vez de ficar
    `pendente` para sempre (KAM-368, criterio 3).
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        return confirmar_no_cursor(
            cursor, tenant_id, contact_id, pendente, canal_msg_id, valor_minor, agora,
            numerario_ligado=numerario_ligado, incompletos=incompletos,
        )


def confirmar_no_cursor(
    cursor: Any,
    tenant_id: str,
    contact_id: str,
    pendente: Pendente,
    canal_msg_id: str,
    valor_minor: int,
    agora: datetime.datetime,
    *,
    numerario_ligado: bool = False,
    accao_de: str | None = None,
    incompletos: bool = False,
) -> Confirmacao:
    """O corpo do `confirmar`, na transaccao de quem chama.

    `accao_de`: a accao e do dono, e quem confirma pode ser a segunda pessoa (KAM-433).
    """
    if dono_novo.em_espera(cursor, tenant_id, contact_id) is not None:
        return Confirmacao(
            "rejeita", dono_novo.MOTIVO, pendente.numero_publico, False, pendente.numerario
        )
    numerario = numerario_ligado and pendente.numerario
    com_numerario = SQL_NUMERARIO_RECEBER if numerario else SQL_MANUAL_CONFIRMAR
    cursor.execute(
        SQL_PAGAMENTO_RECEBER if incompletos else com_numerario,
        (pendente.charge_id, contact_id, canal_msg_id, valor_minor),
    )
    id_, _evento, estado, decisao, motivo, _bate, _sinal, repetida = cursor.fetchone()
    parte = None
    if decisao == "parcial":
        cursor.execute(incompletos_.SQL_PARTE_REGISTADA, (tenant_id, id_))
        lida = cursor.fetchone()
        parte = None if lida is None or None in lida else (int(lida[0]), int(lida[1]))
    if decisao == "confirma" and pendente.action_id is not None:
        cursor.execute(
            accoes.SQL_CONFIRMAR,
            (agora, tenant_id, pendente.action_id, accao_de or pendente.accao_de or contact_id, agora),
        )
        if cursor.fetchone() is None:
            cursor.execute(accoes.SQL_EXPIRAR, (tenant_id, pendente.action_id, agora))
    return Confirmacao(
        decisao, motivo, pendente.numero_publico, bool(repetida), numerario,
        incompletos=incompletos, estado=estado, parte=parte,
    )


def ler_mensagem_do_dono(texto: str) -> tuple[str | None, int] | None:
    """`(numero_publico, valor_minor)` da mensagem do dono, ou `None` se nao for so isso.

    Duas formas, e nenhuma pelo modelo (decisao 3 do fundador):

    * **so um valor** — «25000», «25 000», «25.000», «25 000 Kz» — da
      `(None, valor)`. Quem o le e o *parser* do orcamento
      (`regras.ler_valor_do_dono`), em centimos (`MINOR_POR_KZ` = 100 do
      `dinheiro.ts`). Exige um algarismo: «dois» sozinho e conversa;
    * **o numero do pedido e o valor** — «7K3M9QXA 25 000» — da
      `(numero, valor)`. O numero sao oito caracteres da classe do
      `numero_publico`, e vem **primeiro**: um valor so e lido antes, e
      «25 000» nunca e o pedido «25».
    """
    limpo = " ".join(texto.split())
    primeiro, _espaco, resto = limpo.partition(" ")
    if resto and re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{8}", primeiro.upper()):
        valor = _valor(resto)
        if valor is not None:
            return primeiro.upper(), valor
    valor = _valor(limpo)
    return (None, valor) if valor is not None else None


def ler_recebimento(texto: str) -> tuple[str, int] | None:
    """O mesmo que o `ler_mensagem_do_dono`, nas formas em que se escreve sem pensar (KAM-401).

    «7K3M9QXA: 25000», «Pedido 7K3M9QXA 25 000», «25000 7K3M9QXA». Qualquer outra palavra
    («nao recebi 25000 do pedido…») nao confirma nada: o dono ouve como se escreve.
    """
    limpo = " ".join(re.sub(r"[:;=]|(?<=\s)-(?=\s)", " ", texto).split())
    # O «nº» salta-se, e um numero de pedido que comeca por N nao.
    limpo = re.sub(
        r"^(?:o )?pedido (?:n(?![0-9A-HJKMNP-TV-Z]{7} )\S* )?", "", limpo, flags=re.IGNORECASE
    )
    lida = ler_mensagem_do_dono(limpo)
    if lida is not None and lida[0] is not None:
        return lida[0], lida[1]
    valor, _espaco, numero = limpo.rpartition(" ")
    if not re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{8}", numero.upper()):
        return None
    lido = _valor(valor)
    return None if lido is None else (numero.upper(), lido)


def numeros_no_texto(texto: str) -> list[str]:
    """As palavras com a forma de um numero de pedido, as que tem algarismos primeiro."""
    achados = re.findall(r"\b[0-9A-HJKMNP-TV-Z]{8}\b", texto.upper())
    return sorted(dict.fromkeys(achados), key=lambda n: not re.search(r"\d", n))[:3]


def _valor(texto: str) -> int | None:
    if not re.search(r"\d", texto):
        return None
    try:
        return regras.ler_valor_do_dono(texto)
    except regras.ValorRecusadoError:
        return None


# ------------------------------------------------------------------ a porta


class PortaDePagamentoManual:
    """A porta `pagamentos_manuais` das `Dependencias`: o no `confirm` do dono chama-a.

    Uma ligacao por chamada, aberta e fechada aqui, pela razao da
    `PortaDeConfirmacao`: e raro, e uma tomada guardada pedia um trinco para
    nada. O papel e o `kamba_app`, que tem `EXECUTE` na `manual_confirmar`.
    """

    __slots__ = (
        "_abrir", "_aviso", "_relogio", "_entrega_quando_volta", "_aviso_ao_dono", "_numerario",
        "incompletos",
    )

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        relogio: Callable[[], datetime.datetime] | None = None,
        aviso: Callable[[str], None] | None = None,
        entrega_quando_volta: bool = False,
        aviso_ao_dono: Callable[[str], None] | None = None,
        numerario: bool = False,
        incompletos: bool = False,
    ) -> None:
        self._abrir = abrir_ligacao
        self._relogio = relogio or (lambda: datetime.datetime.now(datetime.UTC))
        self._aviso = aviso or (lambda _motivo: None)
        #: KAM-368: a flag `KAMBA_AVISO_AO_DONO_QUANDO_VOLTA`, e o registo dos
        #: avisos ao dono (o mesmo `outcome` dos que nao saem, achado 1).
        self._entrega_quando_volta = entrega_quando_volta
        self._aviso_ao_dono = aviso_ao_dono or (lambda _motivo: None)
        #: KAM-401: a flag `KAMBA_NUMERARIO`.
        self._numerario = numerario
        #: KAM-403: a flag `KAMBA_PAGAMENTOS_INCOMPLETOS`.
        self.incompletos = incompletos

    def _com_ligacao(self, funcao: Callable[..., Any], *argumentos: Any, **opcoes: Any) -> Any:
        ligacao = self._abrir()
        try:
            return funcao(ligacao, *argumentos, **opcoes)
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a operacao ja aconteceu ou ja falhou
                pass

    async def pendentes(self, tenant_id: str, contact_id: str) -> list[Pendente]:
        return await asyncio.to_thread(
            self._com_ligacao, pendentes, tenant_id, contact_id, self._relogio(),
            incompletos=self.incompletos,
        )

    async def numerario(
        self, tenant_id: str, contact_id: str, numero_publico: str
    ) -> NumerarioDoPedido | None:
        """O pedido em numerario com este numero (KAM-401). `None` com a flag desligada."""
        if not self._numerario:
            return None
        return await asyncio.to_thread(
            self._com_ligacao, numerario_do_pedido, tenant_id, contact_id, numero_publico,
            self._relogio(), self.incompletos,
        )

    async def recusar(self, tenant_id: str, contact_id: str, charge_id: str, canal_msg_id: str) -> bool:
        """O «nao recebi» do dono (KAM-403)."""
        return await asyncio.to_thread(
            self._com_ligacao, incompletos_.recusar, tenant_id, contact_id, charge_id, canal_msg_id
        )

    async def paradas(self, tenant_id: str, contact_id: str) -> bool:
        """A KAMBA parou as confirmacoes desta loja, ou desta pessoa (KAM-495)."""
        return await asyncio.to_thread(
            self._com_ligacao, confirmacoes_paradas.ler, tenant_id, contact_id
        )

    async def em_espera(self, tenant_id: str, contact_id: str) -> datetime.datetime | None:
        """Quando passa a espera do dono que trocou de numero ha pouco (KAM-497); `None` se ja confirma."""
        return await asyncio.to_thread(self._com_ligacao, dono_novo.ler, tenant_id, contact_id)

    async def ja_respondida_no_painel(
        self, tenant_id: str, contact_id: str, charge_id: str | None
    ) -> resposta_no_painel.Respondida | None:
        """O pagamento que o dono respondeu no painel e a que um valor solto pode referir-se (KAM-525)."""
        return await asyncio.to_thread(
            self._com_ligacao, resposta_no_painel.ler, tenant_id, contact_id, charge_id, self._relogio()
        )

    async def respondido_no_painel(
        self, tenant_id: str, contact_id: str, pendente: Pendente, decisao: str, canal_msg_id: str
    ) -> None:
        """Diz na conversa do dono que a pergunta ja tem resposta. O pagamento ja ficou decidido, e uma
        falha aqui nao pode dizer ao painel que nao ficou."""
        try:
            await asyncio.to_thread(
                self._com_ligacao, resposta_no_painel.dizer_na_conversa, tenant_id, contact_id,
                pendente.charge_id, pendente.numero_publico, decisao, pendente.numerario, canal_msg_id,
                self._relogio(), self._aviso_ao_dono,
            )
        except Exception:  # noqa: BLE001
            self._aviso_ao_dono(AVISO_DO_PAINEL_FALHOU)

    async def ao_dono_escrever(self, invocacao: Any) -> int:
        """Os avisos retidos saem quando o dono escreve (KAM-368, via b).

        Corre no gancho do `ExecutorDeTurnos` que ja liberta as propostas do
        cliente, antes do grafo: o dono le o aviso antes da resposta ao que
        escreveu. Uma mensagem de cliente nao vai a base por isto.
        """
        if not self._entrega_quando_volta or getattr(invocacao, "persona", None) != PERSONA_DONO:
            return 0
        try:
            entregues = await asyncio.to_thread(
                self._com_ligacao,
                entregar_avisos,
                invocacao.tenant_id,
                invocacao.contact_id,
                self._relogio(),
                10,
                self._aviso_ao_dono,
                self.incompletos,
            )
        except Exception:  # noqa: BLE001 — quem chama engole; o registo e o rasto (achado 2)
            self._aviso_ao_dono(AVISO_ENTREGA_FALHOU)
            return 0
        if entregues:
            self._aviso_ao_dono(AVISO_ENTREGUE_QUANDO_VOLTA)
        return entregues

    async def cobra_pela_manual(
        self, tenant_id: str, total_minor: int, *, escolhida: bool = False, numerario: bool = False
    ) -> bool:
        try:
            return await asyncio.to_thread(
                self._com_ligacao, cobra_pela_manual, tenant_id, total_minor, escolhida, numerario
            )
        except Exception:
            # O no cai na frase de sempre; sem isto a queda nao deixava rasto.
            self._aviso("leitura_da_loja_falhou")
            raise

    async def confirmar(
        self, tenant_id: str, contact_id: str, pendente: Pendente, canal_msg_id: str, valor_minor: int
    ) -> Confirmacao:
        return await asyncio.to_thread(
            self._com_ligacao,
            confirmar,
            tenant_id,
            contact_id,
            pendente,
            canal_msg_id,
            valor_minor,
            self._relogio(),
            numerario_ligado=self._numerario,
            incompletos=self.incompletos,
        )


# ------------------------------------------------------------------ a tool


# Sem *docstring*: a de um modelo Pydantic vai ao esquema e, por ele, ao modelo de
# linguagem (a licao do `get_store_info.py`).
class ArgumentosDeDeclararPagamento(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pedido: str | None = Field(default=None, pattern=r"^[0-9A-HJKMNP-TV-Z]{1,8}$")


def executores(
    relogio: Callable[[], datetime.datetime] | None = None,
    *,
    escolher_por_declarar: bool = False,
    com_prazo: bool = False,
    incompletos: bool = False,
    comprovativo: bool = False,
    aviso: Callable[[str], None] | None = None,
) -> dict[str, Executor]:
    """O executor do `declarar_pagamento`, com o relogio do processo (ou o de um ensaio).

    `escolher_por_declarar` e a flag `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO` (ver o
    `declarar`). Com `comprovativo` (KAM-402), a resposta diz se ha um a pedir. O `aviso` recebe o motivo de um aviso ao dono que nao saiu
    (KAM-368, criterio 1).

    O contacto e a mensagem sao os do `ToolContext` (`contact_id`, `turn_id`, que
    e o `wamid` da mensagem de entrada), e nunca argumentos: um `contact_id` no
    esquema era um cliente a declarar o pagamento de outro.
    """
    agora = relogio or (lambda: datetime.datetime.now(datetime.UTC))

    def declarar_pagamento(pedido: Pedido) -> Resposta:
        if pedido.ligacao is None:
            raise RuntimeError(
                "o `declarar_pagamento` escreve na base e precisa de ligacao: uma "
                "especificacao `plataforma` sem tomada e defeito de registo"
            )
        args = pedido.args
        assert isinstance(args, ArgumentosDeDeclararPagamento)
        try:
            declaracao = declarar(
                pedido.ligacao,
                pedido.ctx.tenant_id,
                pedido.ctx.contact_id,
                pedido.ctx.turn_id,
                args.pedido,
                agora(),
                escolher_por_declarar=escolher_por_declarar,
                com_prazo=com_prazo,
                incompletos=incompletos,
                suprimido=aviso,
            )
        except PagamentoManualRecusadoError as erro:
            raise ErroDeBackend(NOT_FOUND, erro.codigo) from None
        if declaracao.desfecho == JA_PAGO:
            # O estado lido da base e o «evento» que deixa a guarda de saida
            # aceitar «pago» (criterio 6 do KAM-033): a frase cita a base.
            return Resposta(data={"desfecho": JA_PAGO, "estado": ESTADO_PAGO})
        if declaracao.desfecho == FORA_DO_PRAZO:
            return Resposta(data={
                "desfecho": FORA_DO_PRAZO,
                "order_id": declaracao.order_id,
                "numero_publico": declaracao.numero_publico,
            })
        pede = comprovativo and declaracao.desfecho in (DECLARADO, JA_DECLARADO) and not declaracao.numerario
        return Resposta(data={
            "desfecho": declaracao.desfecho,
            **({"pede_comprovativo": True} if pede else {}),
            # KAM-584: o cliente le de que pedido e a declaracao, e corrige-a se nao era esse.
            **({"numero_publico": declaracao.numero_publico} if declaracao.numero_publico else {}),
            **({"a_nascer": list(declaracao.a_nascer)} if declaracao.a_nascer else {}),
            **(
                {"fora_do_prazo": [{"order_id": f.order_id, "numero_publico": f.numero_publico}
                                   for f in declaracao.fora_do_prazo]}
                if declaracao.fora_do_prazo else {}
            ),
        })

    return {"declarar_pagamento": declarar_pagamento}


MODELOS: Final = {"declarar_pagamento": ArgumentosDeDeclararPagamento}
