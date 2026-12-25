"""A segunda pessoa que confirma um pagamento, pelo WhatsApp (KAM-433).

Acima do `manual_dupla_acima_minor` a base pede duas pessoas (M-5, `0032` e `0117`). A
primeira e o dono; a segunda e um confirmador da `payment_confirmers` com
`pode_segunda_aprovacao`, e no canal e um contacto como outro qualquer: a loja tem **um** dono
(`contacts_um_dono`, `0070`).

    o dono confirma -> `exige_segunda` -> pede-se a segunda pessoa, sem dizer o valor
    ela escreve «<numero do pedido> <valor>» -> a mesma funcao da base decide

**Nao ganha a persona `dono`**, que lhe abria a loja inteira: so a mensagem que confirma sai do
caminho de sempre, e tudo o resto que escrever e conversa de cliente. **Quem decide e a base**:
quem confirma, o valor, os limites e a segunda aprovacao sao da `manual_confirmar` e da
`numerario_receber`. Este modulo escolhe a cobranca e diz a decisao.

## O que se confere aqui antes de chamar a base

Numa transferencia, qualquer rejeicao devolve a cobranca a `emitida` e o cliente tem de dizer
outra vez que pagou. Por isso nao chega a base o que se sabe que ela rejeita sem proveito:

* o dono que repete o valor enquanto falta a outra pessoa (`mesmo_confirmador`);
* a segunda pessoa que e quem comprou, ou quem declarou o pagamento: nem ve o pedido.

Um valor errado da segunda pessoa rejeita, como o do dono: e o M-4. **So com o numero do pedido
escrito**: ela tambem compra na loja, e um telefone ou uma quantidade nao decidem dinheiro.

## O aviso

So com a janela dela aberta, e nunca por *template* (a regra do KAM-118 e do KAM-368). Com ela
fechada, o dono ouve que lhe peca para escrever a loja, e o aviso sai nessa altura. A chave leva
o dia: no maximo um por dia e por pedido, a cada pessoa.

O desfecho ao dono segue a mesma regra: com a janela dele fechada, sai quando ele escrever
(`entregar_desfechos`), se entretanto nada mudou na cobranca.
"""

from __future__ import annotations

import asyncio
import datetime
import zoneinfo
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard

from ..contacto_vigente import contacto_vigente
from ..contexto import PERSONA_CLIENTE, PERSONA_DONO
from ..eventos.pela_resposta import MODO_DO_BOT, janela_aberta
from ..saida import INICIO_DO_TURNO, gravar_resposta
from . import confirmacoes_paradas, orcamento
from . import pagamento_manual as pm
from . import pagamentos_incompletos

LUANDA: Final = zoneinfo.ZoneInfo("Africa/Luanda")

# O que aconteceu ao pedido a segunda pessoa, para a frase do dono.
AVISADA: Final = "avisada"
POR_AVISAR: Final = "por_avisar"
FORA_DO_BOT: Final = "fora_do_bot"
SEM_NINGUEM: Final = "sem_ninguem"
SEGUNDA_PARADA: Final = "segunda_parada"

#: Um valor destes e um telefone (nove algarismos), e nao um pagamento. Em centimos.
TELEFONE_MINOR: Final = 10_000_000_000
#: O desfecho retido entrega-se ao dono ate aqui. *Proposta*.
VALIDADE_DO_DESFECHO: Final = datetime.timedelta(days=7)
#: Esta leitura corre em cada mensagem de cliente, dentro da tranca da conversa.
PRAZO_S: Final = 10.0

# --------------------------------------------------------------- os textos
#
# *Proposta*, todos: o Armando aprova-os antes de a flag se ligar em producao. Nenhum diz o
# valor (e o que a pessoa tem de ver por si).

PEDIDO_A_SEGUNDA: Final = (
    "O dono da loja confirmou o pagamento do pedido {numero_publico}, e falta a sua "
    "confirmação. Veja o valor na app do banco da loja: uma imagem de comprovativo não é "
    "prova.\nDepois escreva o número do pedido e o valor, assim: {numero_publico} <valor>."
)
PEDIDO_A_SEGUNDA_EM_NUMERARIO: Final = (
    "O dono da loja confirmou que recebeu o dinheiro do pedido {numero_publico}, e falta a sua "
    "confirmação. Conte o dinheiro antes de responder.\n"
    "Depois escreva o número do pedido e o valor, assim: {numero_publico} <valor>."
)
#: Ao dono, no lugar da `SEGUNDA`: o que falta, e o que ele tem de fazer.
AO_DONO: Final = {
    AVISADA: (
        "Já tenho a sua confirmação do pedido {numero_publico}. Pedi à outra pessoa da loja que "
        "confirme também. Até lá, o pedido ainda não está pago."
    ),
    POR_AVISAR: (
        "Já tenho a sua confirmação do pedido {numero_publico}, e falta a da outra pessoa da "
        "loja. Peça-lhe que escreva «olá» a este número, para receber o pedido de confirmação. "
        "Até lá, o pedido ainda não está pago."
    ),
    FORA_DO_BOT: (
        "Já tenho a sua confirmação do pedido {numero_publico}, e falta a da outra pessoa da "
        "loja. A conversa dela com este número está entregue a um colega, e por isso não lhe "
        "consigo pedir. Quando esse atendimento acabar, peça-lhe que escreva «olá». Até lá, o "
        "pedido ainda não está pago."
    ),
    SEM_NINGUEM: (
        "Já tenho a sua confirmação do pedido {numero_publico}, mas este valor precisa de uma "
        "segunda pessoa e a loja não tem nenhuma registada. Fale com a KAMBÁ. O pedido ainda "
        "não está pago."
    ),
    SEGUNDA_PARADA: confirmacoes_paradas.SEGUNDA_PARADA,
}
CONFIRMADO: Final = "Obrigado. O pagamento do pedido {numero_publico} ficou confirmado."
CONFIRMADO_AO_DONO: Final = (
    "A outra pessoa da loja também confirmou o pagamento do pedido {numero_publico}. O pedido "
    "está pago."
)
VALOR_NAO_BATE: Final = (
    "O valor não bate com o do pedido {numero_publico}, e o pagamento não foi confirmado. O "
    "cliente tem de dizer outra vez que pagou, e o dono da loja volta a confirmar primeiro."
)
VALOR_NAO_BATE_AO_DONO: Final = (
    "A outra pessoa da loja escreveu um valor que não bate com o do pedido {numero_publico}, e "
    "o pagamento não foi confirmado. Veja a app do banco: o cliente tem de dizer outra vez que "
    "pagou."
)
#: Em numerario a cobranca nao se move: corrige-se com outra mensagem.
VALOR_NAO_BATE_EM_NUMERARIO: Final = (
    "O valor não bate com o do pedido {numero_publico}, e o pagamento não foi confirmado. Conte "
    "outra vez e escreva o número do pedido e o valor."
)
NAO_CONFIRMADO: Final = "O pagamento do pedido {numero_publico} não foi confirmado."
COMO_CONFIRMAR: Final = (
    "Para confirmar o pagamento, escreva só o número do pedido e o valor, assim: "
    "{numero_publico} <valor>."
)
QUAL_PEDIDO: Final = (
    "Há mais de um pagamento à espera da sua confirmação. Escreva o número do pedido e o valor, "
    "assim: <número do pedido> <valor>."
)
NAO_ESPERA: Final = "O pedido {numero_publico} não está à espera da sua confirmação."

# ------------------------------------------------------------------- o SQL

#: O contacto pode dar a segunda aprovacao, e nao e o dono (esse tem o caminho dele).
SQL_PODE_DAR_A_SEGUNDA: Final = (
    "SELECT 1 FROM platform.payment_confirmers p "
    "JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = p.contact_id "
    "WHERE p.tenant_id = %s AND p.contact_id = %s AND p.ativo AND p.pode_segunda_aprovacao "
    "AND k.papel <> 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL"
)

#: A primeira aprovacao da ronda a correr: a leitura do `v_primeira` das duas funcoes. Uma
#: declaracao nova, o silencio do dono (F-18), o «nao recebi» dele (KAM-403) ou uma recusa da KAMBA
#: (`0129`) fecham a anterior.
_PRIMEIRA_DA_RONDA: Final = (
    "SELECT m.id, m.actor_contact_id, EXISTS (SELECT 1 FROM platform.manual_confirmations h "
    "WHERE h.tenant_id = m.tenant_id AND h.charge_id = m.charge_id AND h.decisao = 'retem' "
    "AND h.criado_at >= m.criado_at) AS retida, m.valor_declarado_minor "
    "FROM platform.manual_confirmations m "
    "WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id AND m.fase = 'confirmacao' "
    "AND m.decisao = 'exige_segunda' AND m.valor_bate "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations r "
    "WHERE r.tenant_id = m.tenant_id AND r.charge_id = m.charge_id "
    "AND ((r.fase = 'declaracao_cliente' AND r.criado_at > m.criado_at) "
    "OR ((r.decisao = 'parcial' OR r.motivo IN ('silencio_do_dono', 'nao_recebido', "
    "'recusado_pela_kamba')) "
    "AND r.criado_at >= m.criado_at))) "
    # KAM-495: a de quem a KAMBA parou depois de a dar.
    "AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at) "
    "ORDER BY m.criado_at DESC, m.id DESC LIMIT 1"
)
SQL_PRIMEIRA: Final = (
    "SELECT p.id, p.actor_contact_id, p.retida, p.valor_declarado_minor "
    "FROM platform.payment_charges c "
    f"JOIN LATERAL ({_PRIMEIRA_DA_RONDA}) p ON true "
    "WHERE c.tenant_id = %s AND c.id = %s AND c.estado = 'pendente_confirmacao'"
)

#: Os pagamentos a espera da segunda aprovacao **deste** contacto. Nem o que ele comprou, nem o
#: que declarou, nem o que ja confirmou.
SQL_A_ESPERA: Final = (
    "SELECT c.id, o.numero_publico, c.metodo, p.id, a.action_id, a.contact_id, "
    "platform.ten_tecto(c.tenant_id, 'manual_dupla_acima_minor'), p.retida "
    "FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"JOIN LATERAL ({_PRIMEIRA_DA_RONDA}) p ON true "
    "LEFT JOIN platform.owner_actions a ON a.tenant_id = c.tenant_id AND a.ref = c.id::text "
    "AND a.tipo = %s AND a.estado = 'pendente' "
    "WHERE c.tenant_id = %s AND c.provider = %s AND c.estado = 'pendente_confirmacao' "
    f"AND p.actor_contact_id <> %s AND {contacto_vigente('o')} <> %s "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations d "
    "WHERE d.tenant_id = c.tenant_id AND d.charge_id = c.id "
    "AND d.fase = 'declaracao_cliente' AND d.actor_contact_id = %s) "
    "ORDER BY c.criado_at, c.id LIMIT 20"
)

#: Quem pode dar a segunda aprovacao desta cobranca, com a conversa mais util de cada um.
SQL_QUEM_AVISAR: Final = (
    "SELECT p.contact_id, v.id, v.window_expires_at, v.mode, "
    "platform.confirmacoes_suspensas(p.contact_id) "
    "FROM platform.payment_confirmers p "
    "JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = p.contact_id "
    "JOIN platform.payment_charges c ON c.tenant_id = p.tenant_id AND c.id = %s "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "LEFT JOIN LATERAL (SELECT x.id, x.window_expires_at, "
    # Um *handoff* a espera tambem tira a palavra ao bot (`SQL_PALAVRA_DA_CONVERSA`).
    "CASE WHEN EXISTS (SELECT 1 FROM platform.handoffs h WHERE h.tenant_id = x.tenant_id "
    "AND h.conversation_id = x.id AND h.status = 'waiting') THEN 'handoff' "
    "ELSE x.mode::text END AS mode FROM platform.conversations x "
    "WHERE x.tenant_id = p.tenant_id AND x.contact_id = p.contact_id "
    "ORDER BY (x.mode = %s) DESC, x.window_expires_at DESC NULLS LAST LIMIT 1) v ON true "
    "WHERE p.tenant_id = %s AND p.ativo AND p.pode_segunda_aprovacao AND p.contact_id <> %s "
    "AND k.papel <> 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL "
    f"AND p.contact_id <> {contacto_vigente('o')} "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations d "
    "WHERE d.tenant_id = c.tenant_id AND d.charge_id = c.id "
    "AND d.fase = 'declaracao_cliente' AND d.actor_contact_id = p.contact_id) "
    "ORDER BY p.contact_id"
)

#: Um pedido da loja com este numero: separa um numero verdadeiro de uma palavra de oito letras.
SQL_HA_O_PEDIDO: Final = (
    "SELECT 1 FROM platform.orders_mirror WHERE tenant_id = %s AND numero_publico = %s"
)
SQL_JA_RESPONDIDA: Final = (
    "SELECT 1 FROM platform.agent_replies WHERE tenant_id = %s AND chave = %s"
)

#: O dono ainda nao ouviu o passo `m`: o que ja saiu nao ocupa o `LIMIT` das duas leituras.
POR_DIZER_AO_DONO: Final = (
    "AND NOT EXISTS (SELECT 1 FROM platform.agent_replies a WHERE a.tenant_id = m.tenant_id AND a.chave = "
    "'pagamento:' || m.charge_id::text || ':' || m.canal_msg_id || ':segunda_ao_dono') "
)

#: O ultimo passo de cada cobranca, quando foi da segunda pessoa e depois de o dono confirmar.
SQL_DESFECHOS: Final = (
    "SELECT m.charge_id, o.numero_publico, c.metodo, m.canal_msg_id, m.decisao, m.motivo "
    "FROM platform.manual_confirmations m "
    "JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "WHERE m.tenant_id = %s AND m.criado_at > %s AND m.actor_contact_id <> %s "
    "AND m.decisao IN ('confirma', 'retem', 'rejeita') "
    "AND EXISTS (SELECT 1 FROM platform.manual_confirmations d WHERE d.tenant_id = m.tenant_id "
    "AND d.charge_id = m.charge_id AND d.decisao = 'exige_segunda' AND d.actor_contact_id = %s "
    "AND d.criado_at < m.criado_at) "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations s WHERE s.tenant_id = m.tenant_id "
    "AND s.charge_id = m.charge_id AND s.fase <> 'comprovativo_cliente' AND s.criado_at > m.criado_at) "
    f"{POR_DIZER_AO_DONO}"
    "ORDER BY m.criado_at, m.id LIMIT 10"
)


@dataclass(frozen=True, slots=True)
class AEspera:
    """Um pagamento com a primeira aprovacao dada, a espera desta pessoa."""

    pendente: pm.Pendente
    #: O id da primeira aprovacao: faz a chave do aviso.
    primeira: str
    #: De quem e a accao: fecha-se em nome dele.
    dono: str | None
    limiar_minor: int | None
    #: A confirmacao dela ja foi dada, e um limite da loja reteve-a.
    retida: bool = False

    @property
    def pede_se(self) -> bool:
        """Retida, uma transferencia espera pela KAMBA; em numerario volta-se a escrever."""
        return self.pendente.numerario or not self.retida


def _texto(valor: Any) -> str:
    return str(valor).lower() if valor is not None else ""


def _a_espera(
    cursor: Any, tenant_id: str, contact_id: str, numerario_ligado: bool
) -> list[AEspera]:
    cursor.execute(
        SQL_A_ESPERA,
        (pm.TIPO_DA_ACCAO, tenant_id, pm.PROVIDER_MANUAL, contact_id, contact_id, contact_id),
    )
    return [
        AEspera(
            pm.Pendente(
                _texto(accao) or None, _texto(cobranca), str(numero), metodo == pm.METODO_EM_NUMERARIO
            ),
            _texto(primeira),
            _texto(dono) or None,
            None if limiar is None else int(limiar),
            bool(retida),
        )
        for cobranca, numero, metodo, primeira, accao, dono, limiar, retida in cursor.fetchall()
        # Sem a `KAMBA_NUMERARIO`, a base recusa confirmar dinheiro a mao, e o turno repetia-se.
        if numerario_ligado or metodo != pm.METODO_EM_NUMERARIO
    ]


# --------------------------------------------------------------- os avisos


def _pedir(
    cursor: Any,
    tenant_id: str,
    pessoa: tuple[str, Any],
    espera_por: tuple[pm.Pendente, str],
    agora: datetime.datetime,
) -> str | None:
    """O pedido de confirmacao a uma pessoa. `None` se ja tinha saido hoje."""
    contact_id, conversa = pessoa
    pendente, primeira = espera_por
    modelo = PEDIDO_A_SEGUNDA_EM_NUMERARIO if pendente.numerario else PEDIDO_A_SEGUNDA
    dia = agora.astimezone(LUANDA).date().isoformat()
    return gravar_resposta(
        cursor,
        _conversa(tenant_id, contact_id, conversa),
        modelo.format(numero_publico=pendente.numero_publico),
        chave=f"pagamento:{pendente.charge_id}:{primeira}:segunda:{contact_id}:{dia}",
        turno_iniciado_em=agora,
    )


def _conversa(tenant_id: str, contact_id: str, conversa: Any) -> dict[str, str]:
    return {
        "tenant_id": tenant_id,
        "contact_id": contact_id,
        "conversation_id": _texto(conversa),
        "thread_id": f"{tenant_id}:{contact_id}",
    }


def pedir_a_segunda(
    cursor: Any,
    tenant_id: str,
    pendente: pm.Pendente,
    primeira: tuple[str, str],
    agora: datetime.datetime,
    suprimido: Callable[[str], None],
) -> str:
    """Pede a quem pode dar a segunda aprovacao. Diz se alguem recebeu."""
    primeira_id, quem_ja_confirmou = primeira
    cursor.execute(
        SQL_QUEM_AVISAR, (pendente.charge_id, MODO_DO_BOT, tenant_id, quem_ja_confirmou)
    )
    registadas = cursor.fetchall()
    pessoas = [p[:4] for p in registadas if not p[4]]
    recebeu, com_o_bot = False, False
    for contact_id, conversa, expira, modo in pessoas:
        com_o_bot = com_o_bot or conversa is None or modo == MODO_DO_BOT
        if conversa is None or not janela_aberta((expira, modo), agora):
            continue
        _pedir(cursor, tenant_id, (_texto(contact_id), conversa), (pendente, primeira_id), agora)
        recebeu = True
    if recebeu:
        return AVISADA
    if registadas and not pessoas:
        suprimido("segunda_pessoa_parada")
        return SEGUNDA_PARADA
    suprimido("aviso_a_segunda_pessoa_por_entregar" if pessoas else "loja_sem_segunda_pessoa")
    if not pessoas:
        return SEM_NINGUEM
    return POR_AVISAR if com_o_bot else FORA_DO_BOT


# ----------------------------------------------------- a confirmacao do dono


def _primeira(cursor: Any, tenant_id: str, charge_id: str) -> tuple[str, str, bool, int] | None:
    cursor.execute(SQL_PRIMEIRA, (tenant_id, charge_id))
    linha = cursor.fetchone()
    if linha is None:
        return None
    return _texto(linha[0]), _texto(linha[1]), bool(linha[2]), int(linha[3])


def confirmar_pelo_dono(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    pendente: pm.Pendente,
    canal_msg_id: str,
    valor_minor: int,
    agora: datetime.datetime,
    *,
    numerario_ligado: bool = False,
    incompletos: bool = False,
    suprimido: Callable[[str], None] | None = None,
) -> pm.Confirmacao:
    """O `confirmar`, e o pedido a segunda pessoa na mesma transaccao.

    O dono que ja confirmou e escreve outra vez nao vai a base: a `manual_confirmar` rejeitava
    com `mesmo_confirmador` e o cliente tinha de dizer outra vez que pagou. Vale como insistir:
    o aviso repete-se, no maximo uma vez por dia. Com `incompletos`, **outro valor** e uma
    correccao, e vai: a base troca a primeira confirmacao, e continua a faltar outra pessoa.
    """
    registar = suprimido or (lambda _motivo: None)
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        dada = _primeira(cursor, tenant_id, pendente.charge_id)
        ja_disse = dada is not None and dada[1] == _texto(contact_id)
        corrige = ja_disse and incompletos and not dada[2] and dada[3] != valor_minor
        if ja_disse and not corrige:
            if confirmacoes_paradas.paradas(cursor, contact_id):
                return pm.Confirmacao(
                    "rejeita", confirmacoes_paradas.MOTIVO, pendente.numero_publico, True
                )
            if dada[2] and not pendente.numerario:
                return pm.Confirmacao("retem", None, pendente.numero_publico, True)
            decidida = pm.Confirmacao(
                "exige_segunda", None, pendente.numero_publico, True, pendente.numerario
            )
        else:
            decidida = pm.confirmar_no_cursor(
                cursor, tenant_id, contact_id, pendente, canal_msg_id, valor_minor, agora,
                numerario_ligado=numerario_ligado, incompletos=incompletos,
            )
            if decidida.decisao != "exige_segunda":
                return decidida
            dada = _primeira(cursor, tenant_id, pendente.charge_id)
        if dada is None:
            # A mesma mensagem outra vez, de uma ronda que ja fechou: diz-se o que ficou gravado.
            return decidida
        return pm.Confirmacao(
            decidida.decisao, decidida.motivo, decidida.numero_publico, decidida.repetida,
            decidida.numerario, pedir_a_segunda(cursor, tenant_id, pendente, dada[:2], agora, registar),
        )


# -------------------------------------------------- a mensagem da segunda pessoa


def tratar(
    ligacao: Any,
    invocacao: Any,
    texto: str,
    agora: datetime.datetime,
    *,
    numerario_ligado: bool = False,
    incompletos: bool = False,
    inicio_do_turno: datetime.datetime | None = None,
    suprimido: Callable[[str], None] | None = None,
) -> bool:
    """A mensagem de quem pode dar a segunda aprovacao. `True` se ficou respondida aqui.

    Numa transaccao: a decisao da base, a accao do dono, a resposta e o aviso a ele nascem
    juntos. Uma mensagem ja respondida nao se volta a ler: a lista do que espera ja e outra.
    """
    tenant_id, contact_id = invocacao.tenant_id, _texto(invocacao.contact_id)
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_PODE_DAR_A_SEGUNDA, (tenant_id, contact_id))
        if cursor.fetchone() is None:
            return False
        chave = f"segunda_pessoa:{invocacao.turn_id}"
        cursor.execute(SQL_JA_RESPONDIDA, (tenant_id, chave))
        if cursor.fetchone() is not None:
            return True
        espera = _a_espera(cursor, tenant_id, contact_id, numerario_ligado)
        conversa = _conversa(tenant_id, contact_id, invocacao.conversation_id)
        escolhido = _escolher(cursor, tenant_id, espera, texto)
        if escolhido is None or isinstance(escolhido, str):
            paradas = confirmacoes_paradas.paradas(cursor, contact_id)
            if escolhido is None:
                # A mensagem abriu a janela: o que estava por pedir pede-se agora.
                for alvo in filter(lambda a: a.pede_se and not paradas, espera):
                    _pedir(
                        cursor, tenant_id, (contact_id, invocacao.conversation_id),
                        (alvo.pendente, alvo.primeira), agora,
                    )
                return False
            resposta = confirmacoes_paradas.PARADAS if paradas else escolhido
        else:
            resposta = _confirmar(
                cursor, invocacao, escolhido, agora,
                numerario_ligado=numerario_ligado, incompletos=incompletos, suprimido=suprimido,
            )
        gravar_resposta(
            cursor,
            conversa,
            resposta,
            chave=chave,
            turno_iniciado_em=inicio_do_turno or agora,
        )
        return True


def _escolher(
    cursor: Any, tenant_id: str, espera: list[AEspera], texto: str
) -> tuple[AEspera, int] | str | None:
    """O pagamento e o valor da mensagem, o que lhe responder, ou `None` se nao fala disso.

    `None` deixa-a seguir como conversa de cliente. Esta pessoa tambem compra na loja: «2» e uma
    quantidade, e «gravatas 2» nao e o pedido GRAVATAS.
    """
    lida = pm.ler_recebimento(texto) or pm.ler_mensagem_do_dono(texto)
    if lida is None:
        nomeados = pm.numeros_no_texto(texto)
        for alvo in espera:
            if alvo.pendente.numero_publico in nomeados:
                return COMO_CONFIRMAR.format(numero_publico=alvo.pendente.numero_publico)
        return None
    numero, valor = lida
    if numero is not None:
        for alvo in espera:
            if alvo.pendente.numero_publico == numero:
                return alvo, valor
        cursor.execute(SQL_HA_O_PEDIDO, (tenant_id, numero))
        return NAO_ESPERA.format(numero_publico=numero) if cursor.fetchone() is not None else None
    # Um valor solto nunca decide. Do tamanho do que se lhe pediu, explica-se como se escreve.
    pedidos = [
        a for a in espera
        if a.pede_se and a.limiar_minor is not None and a.limiar_minor < valor < TELEFONE_MINOR
    ]
    if not pedidos:
        return None
    if len(pedidos) > 1:
        return QUAL_PEDIDO
    return COMO_CONFIRMAR.format(numero_publico=pedidos[0].pendente.numero_publico)


def _confirmar(
    cursor: Any,
    invocacao: Any,
    escolhido: tuple[AEspera, int],
    agora: datetime.datetime,
    *,
    numerario_ligado: bool,
    incompletos: bool,
    suprimido: Callable[[str], None] | None,
) -> str:
    """A decisao da base, dita a quem escreveu, e ao dono quando muda alguma coisa para ele."""
    alvo, valor = escolhido
    tenant_id, pendente = invocacao.tenant_id, alvo.pendente
    decidida = pm.confirmar_no_cursor(
        cursor, tenant_id, invocacao.contact_id, pendente, invocacao.turn_id, valor, agora,
        numerario_ligado=numerario_ligado, accao_de=alvo.dono, incompletos=incompletos,
    )
    resposta, ao_dono = _frases(
        decidida.decisao, decidida.motivo, decidida.numerario, incompletos=incompletos
    )
    if ao_dono is not None:
        _dizer_ao_dono(cursor, tenant_id, ao_dono, pendente, invocacao.turn_id, agora, suprimido)
    return resposta.format(numero_publico=pendente.numero_publico)


def _frases(
    decisao: str, motivo: str | None, numerario: bool, *, incompletos: bool = False
) -> tuple[str, str | None]:
    """O que ouve a segunda pessoa, e o que ouve o dono (`None`: nada mudou para ele)."""
    if decisao == "confirma":
        return CONFIRMADO, CONFIRMADO_AO_DONO
    if decisao == "retem":
        retido = pm.RETIDO_EM_NUMERARIO if numerario else pm.RETIDO
        return retido, retido
    if motivo == confirmacoes_paradas.MOTIVO:
        return confirmacoes_paradas.PARADAS, None
    if motivo != "valor_nao_bate":
        return NAO_CONFIRMADO, None
    if incompletos:
        # KAM-403: a cobranca nao se mexe em meio nenhum, e a confirmacao do dono fica.
        return pagamentos_incompletos.SEGUNDA_NAO_BATE, pagamentos_incompletos.SEGUNDA_NAO_BATE_AO_DONO
    if numerario:
        return VALOR_NAO_BATE_EM_NUMERARIO, None
    return VALOR_NAO_BATE, VALOR_NAO_BATE_AO_DONO


def _dizer_ao_dono(
    cursor: Any,
    tenant_id: str,
    modelo: str,
    pendente: pm.Pendente,
    canal_msg_id: str,
    agora: datetime.datetime,
    suprimido: Callable[[str], None] | None,
) -> str | None:
    return orcamento.avisar_o_dono(
        cursor,
        tenant_id,
        modelo.format(numero_publico=pendente.numero_publico),
        f"pagamento:{pendente.charge_id}:{canal_msg_id}:segunda_ao_dono",
        agora,
        suprimido,
    )


def entregar_desfechos(
    ligacao: Any,
    tenant_id: str,
    contact_id: str,
    agora: datetime.datetime,
    suprimido: Callable[[str], None] | None = None,
    *,
    incompletos: bool = False,
) -> int:
    """O que a segunda pessoa decidiu com a janela do dono fechada, quando ele escreve.

    Com a chave de sempre: o que ja saiu fica no `ON CONFLICT`. So o ultimo passo de cada
    cobranca: um cliente que ja voltou a dizer que pagou torna falsa a frase anterior.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(
            SQL_DESFECHOS, (tenant_id, agora - VALIDADE_DO_DESFECHO, contact_id, contact_id)
        )
        entregues = 0
        for cobranca, numero, metodo, mensagem, decisao, motivo in cursor.fetchall():
            pendente = pm.Pendente(
                None, _texto(cobranca), str(numero), metodo == pm.METODO_EM_NUMERARIO
            )
            _resposta, modelo = _frases(
                decisao, motivo, pendente.numerario, incompletos=incompletos
            )
            if modelo is not None and _dizer_ao_dono(
                cursor, tenant_id, modelo, pendente, mensagem, agora, suprimido
            ):
                entregues += 1
        return entregues


# ------------------------------------------------------------------ a porta


class PortaComSegundaPessoa:
    """A `PortaDePagamentoManual` com a `KAMBA_SEGUNDA_PESSOA` ligada.

    Embrulha-a: muda o `confirmar` e o `ao_dono_escrever`, acrescenta a mensagem da segunda
    pessoa, e o resto e o dela.
    """

    __slots__ = ("_porta",)

    def __init__(self, porta: pm.PortaDePagamentoManual) -> None:
        self._porta = porta

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._porta, nome)

    async def ao_dono_escrever(self, invocacao: Any) -> int:
        """Os avisos retidos de sempre, e o que a segunda pessoa decidiu entretanto."""
        entregues = await self._porta.ao_dono_escrever(invocacao)
        if getattr(invocacao, "persona", None) != PERSONA_DONO:
            return entregues
        try:
            return entregues + await asyncio.to_thread(
                self._com_ligacao,
                entregar_desfechos,
                invocacao.tenant_id,
                invocacao.contact_id,
                self._relogio(),
                self._aviso_ao_dono,
                incompletos=self.incompletos,
            )
        except Exception:  # noqa: BLE001 — a mensagem do dono segue; o registo e o rasto
            self._aviso_ao_dono(pm.AVISO_ENTREGA_FALHOU)
            return entregues

    async def confirmar(
        self, tenant_id: str, contact_id: str, pendente: pm.Pendente, canal_msg_id: str, valor_minor: int
    ) -> pm.Confirmacao:
        return await asyncio.to_thread(
            self._com_ligacao,
            confirmar_pelo_dono,
            tenant_id,
            contact_id,
            pendente,
            canal_msg_id,
            valor_minor,
            self._relogio(),
            numerario_ligado=self._numerario,
            incompletos=self.incompletos,
            suprimido=self._aviso_ao_dono,
        )

    async def segunda_pessoa_escreveu(self, invocacao: Any, texto: str) -> bool:
        """`True` se a mensagem era a confirmacao dela e ficou respondida.

        Uma falha numa mensagem com o numero do pedido e o valor **levanta**, e o turno repete-se: seguir para o
        grafo perdia a confirmacao. Nas outras segue, porque esta leitura corre em cada mensagem
        de cliente e nao lhe pode custar a resposta.
        """
        if getattr(invocacao, "persona", None) != PERSONA_CLIENTE:
            return False
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(
                    self._com_ligacao,
                    tratar,
                    invocacao,
                    texto,
                    self._relogio(),
                    numerario_ligado=self._numerario,
                    incompletos=self.incompletos,
                    inicio_do_turno=INICIO_DO_TURNO.get(),
                    suprimido=self._aviso_ao_dono,
                ),
                PRAZO_S,
            )
        except Exception:
            self._aviso("segunda_pessoa_falhou")
            if pm.ler_recebimento(texto) is not None:
                raise
            return False
