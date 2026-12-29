"""O comprovativo que o cliente manda, junto ao pagamento e nunca prova dele (KAM-402).

    «Já paguei» nas instrucoes          -> declara **aquela** cobranca
    imagem ou PDF no passo do pagamento -> junta-se, e o dono ve-o antes de confirmar
    imagem fora do passo                -> o grafo pergunta, com «É um comprovativo»
    esse toque, ou a mesma frase        -> junta-se

Corre antes do grafo e **por regra**: um acto de pagamento nao se decide pelo modelo. O que aqui
nao se resolve (uma legenda com uma pergunta, uma imagem sem cobranca aberta) segue para o grafo.

## O que «no passo do pagamento» quer dizer

O cliente disse que pagou ha menos de uma hora (*proposta*), por toque ou por escrito, ou di-lo nesta
mensagem. So com um pedido nessa situacao: com dois pergunta-se de qual e. Se o diz num texto ao lado
do ficheiro, vale o pedido que o texto nomeia, e nao o que ele tinha declarado antes.

Uma legenda de outro assunto segue para o grafo, e o ficheiro dela nao se junta.

## Uma transaccao

A associacao, a declaracao, a resposta e o aviso ao dono nascem juntos. Uma falha **levanta**, o turno
repete-se, e a resposta ja dada diz que a mensagem esta tratada. A imagem ficou guardada antes disto
(MED), e nao se perde com a falha.

## O que nunca se diz

Que o pagamento esta feito por causa do ficheiro. So a cobranca ja `paga` na base diz «pago».
"""

from __future__ import annotations

import asyncio
import datetime
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard

from ...contacto_vigente import contacto_vigente
from ...contexto import PERSONA_CLIENTE
from ...consultas import SQL_CONTACTO_BLOQUEADO
from ...saida import (
    BOTAO_PROCURAR,
    INICIO_DO_TURNO,
    PREFIXO_DE_PAGO,
    PREFIXO_DE_PAGUEI,
    PREFIXO_DO_ANEXO,
    gravar_resposta,
)
from ...validador.normalizacao import sem_acento
from ...tls import confirmacoes_paradas, orcamento, pagamento_no_painel
from ...tls import pagamento_manual as pm
from ...tls.segunda_pessoa import SQL_JA_RESPONDIDA
from ...turno import INTERVALO_DO_ALBUM_S

VERTICAL: Final = "vendedor"
BOTAO_HUMANO: Final = "falar_com_humano"
TIPOS: Final = ("image", "document")

#: Quanto dura o passo do pagamento depois de o cliente dizer que pagou (*proposta*).
PASSO_DO_PAGAMENTO: Final = datetime.timedelta(hours=1)
#: Um album chega em segundos: o primeiro ficheiro responde pelos outros (o `INTERVALO_DO_ALBUM_S`).
ALBUM: Final = datetime.timedelta(seconds=INTERVALO_DO_ALBUM_S)
#: O tecto de uma ida a base. Passado ele, o turno repete-se.
PRAZO_S: Final = 10.0

# *Proposta*, todos: o Armando ve-os antes de a flag se ligar em producao.
PEDE_O_COMPROVATIVO: Final = (
    "Se o tiver, envie-o aqui em fotografia ou em PDF: ajuda a loja a encontrar a transferência."
)
#: Literais por inteiro, para o `canon/textos-ao-cliente.yaml` os comparar.
TEXTOS_DO_COMPROVATIVO: Final = {
    "recebido": (
        "Recebi o comprovativo do pedido {numero} e deixei-o à vista da loja. Quem confirma o pagamento "
        "é a loja, na conta dela, e a resposta chega-lhe aqui."
    ),
    # Pode nunca chegar a guardar-se, e ninguem o avisa depois: nao promete que esta feito.
    "adiado": (
        "O comprovativo do pedido {numero} ainda não ficou guardado, e continuo a tentar. Se ele não "
        "chegar à loja, ela pode pedir-lhe que o envie outra vez. Quem confirma o pagamento é a loja, "
        "na conta dela, e a resposta chega-lhe aqui."
    ),
    "cheio": (
        "A loja já tem vários comprovativos do pedido {numero}, e não juntei este. Quem confirma o "
        "pagamento é a loja, na conta dela, e a resposta chega-lhe aqui."
    ),
    "de_que_pedido": "Recebi o comprovativo. De que pedido é?",
    "o_que_e": "Recebi o ficheiro, mas não consigo ver o que tem. É o comprovativo do pagamento?",
    "outro_ficheiro": (
        "Não consegui guardar esse ficheiro. Se é o comprovativo do pagamento, envie-o outra vez, "
        "em fotografia ou em PDF."
    ),
    "paga": "O pedido {numero} já está pago. Não precisa de fazer mais nada.",
    # KAM-523: ninguem perguntou pelo pedido, e o ficheiro pode ser a fotografia de outro produto.
    "ficheiro_ja_paga": (
        "O pedido {numero} já está pago, e não precisa de enviar o comprovativo. Se é outra coisa, "
        "escreva o que procura, ou toque numa destas opções."
    ),
    "fechada": (
        "O pedido {numero} já não está à espera de pagamento, e por isso não registei nada. Se pagou, "
        "fale com um colega da loja."
    ),
    "sem_cobranca": (
        "Já não tem nenhum pedido à espera de transferência, e por isso não registei nada. Se pagou, "
        "fale com um colega da loja."
    ),
    "sem_dono": "Não consegui avisar a loja de que pagou. Fale com um colega, por favor.",
}
TEXTOS: Final = {
    **TEXTOS_DO_COMPROVATIVO,
    "declarado": pm.AO_CLIENTE_SEM_NUMERO,
    "declarado_com_pedido": f"{pm.AO_CLIENTE_SEM_NUMERO} {PEDE_O_COMPROVATIVO}",
}
#: A quem ja tinha sido avisado da declaracao. Sem valor, como o `AO_DONO`.
AVISO_AO_DONO: Final = (
    "O cliente do pedido {numero} enviou um comprovativo. Pode vê-lo no painel, na página deste "
    "pagamento. Não é prova: confirme sempre pela app do banco."
)
#: KAM-507. A loja sem a pagina do pagamento no painel nao tem onde o ver.
AVISO_AO_DONO_SEM_PAINEL: Final = (
    "O cliente do pedido {numero} enviou um comprovativo. Não é prova: confirme sempre pela app do "
    "banco."
)

#: As cobrancas por transferencia do contacto: as abertas, as que declarou ha pouco, e as de um
#: pedido que ainda esta a nascer (KAM-535).
SQL_COBRANCAS: Final = (
    "SELECT * FROM (SELECT c.id, o.numero_publico, c.estado, c.criado_at, "
    "c.estado IN ('emitida', 'pendente_confirmacao') "
    "AND o.estado IN ('aguarda_pagamento', 'pendente_confirmacao') AS aberta, "
    "coalesce((SELECT max(d.criado_at) FROM platform.manual_confirmations d "
    "WHERE d.tenant_id = c.tenant_id AND d.charge_id = c.id AND d.fase = 'declaracao_cliente') "
    "> now() - make_interval(secs => %s), false) AS no_passo, "
    f"{pm.A_NASCER} AS a_nascer "
    "FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s "
    "AND c.metodo IS DISTINCT FROM %s) x "
    "WHERE x.aberta OR x.no_passo OR x.a_nascer ORDER BY x.criado_at DESC, x.id LIMIT 10"
)
#: KAM-555: o cliente mudou de meio e pagou pela cobranca que ja tinha. Esta anulou-se, e o pedido esta pago.
PAGA_POR_OUTRA: Final = "paga_por_outra"
_ESTADO: Final = (
    "CASE WHEN c.estado IN ('cancelada', 'expirada') AND EXISTS (SELECT 1 FROM platform.payment_charges p "
    f"WHERE p.tenant_id = c.tenant_id AND p.order_id = c.order_id AND p.estado = 'paga') THEN '{PAGA_POR_OUTRA}' "
    "ELSE c.estado END"
)
#: A cobranca de um toque em «Já paguei», aberta ou nao, se for deste contacto.
SQL_COBRANCA_TOCADA: Final = (
    f"SELECT o.numero_publico, {_ESTADO}, c.metodo FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND c.id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s"
)
#: KAM-584: as que fecharam por prazo depois de nascer uma das que estao por pagar. O cliente pode estar a
#: falar de qualquer delas, como no «ja paguei» (`SQL_EXPIRADOS_DO_CONTACTO`).
SQL_FECHADAS_AO_LADO: Final = (
    "SELECT * FROM (SELECT DISTINCT ON (o.id) c.id, o.numero_publico, c.valid_until FROM platform.payment_charges c "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    f"WHERE c.tenant_id = %s AND {contacto_vigente('o')} = %s AND c.provider = %s "
    "AND c.metodo IS DISTINCT FROM %s AND c.estado = 'expirada' "
    "AND o.estado IN ('aguarda_pagamento', 'expirada') AND c.valid_until > %s "
    "AND NOT EXISTS (SELECT 1 FROM platform.payment_charges v WHERE v.tenant_id = c.tenant_id "
    "AND v.order_id = c.order_id AND v.estado NOT IN ('expirada', 'cancelada')) "
    "AND EXISTS (SELECT 1 FROM platform.payment_charges n "
    "WHERE n.tenant_id = c.tenant_id AND n.id = ANY(%s::uuid[]) AND n.criado_at < c.valid_until) "
    "ORDER BY o.id, c.valid_until DESC) x ORDER BY x.valid_until DESC, x.id LIMIT 2"
)
SQL_FICHEIRO: Final = (
    "SELECT asset_id, estado FROM platform.media_assets "
    "WHERE tenant_id = %s AND wamid = %s AND contact_id = %s ORDER BY criado_at DESC LIMIT 1"
)
#: O do toque e os que vieram no mesmo album.
SQL_DO_ALBUM: Final = (
    "SELECT a.asset_id, a.estado FROM platform.media_assets a "
    "JOIN platform.media_assets t ON t.tenant_id = a.tenant_id AND t.conversation_id = a.conversation_id "
    "AND t.contact_id = a.contact_id "
    "WHERE t.tenant_id = %s AND t.asset_id = %s AND t.contact_id = %s AND a.estado IN ('pendente', 'armazenado') "
    "AND a.criado_at BETWEEN t.criado_at - make_interval(secs => %s) AND t.criado_at + make_interval(secs => %s) "
    "ORDER BY a.asset_id <> t.asset_id, a.criado_at LIMIT 10"
)
#: O ultimo ficheiro da conversa que ainda nao se juntou: e desse que fala «é um comprovativo» escrito.
SQL_ULTIMO_POR_JUNTAR: Final = (
    "SELECT a.asset_id FROM platform.media_assets a "
    "WHERE a.tenant_id = %s AND a.contact_id = %s AND a.conversation_id = %s AND a.estado IN ('pendente', 'armazenado') "
    "AND a.criado_at > now() - make_interval(secs => %s) "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations m WHERE m.tenant_id = a.tenant_id "
    "AND m.canal_msg_id = 'comprovativo:' || a.asset_id::text) "
    "ORDER BY a.criado_at DESC LIMIT 1"
)
SQL_DO_MESMO_ALBUM: Final = (
    "SELECT 1 FROM platform.manual_confirmations WHERE tenant_id = %s AND charge_id = %s "
    "AND fase = 'comprovativo_cliente' AND criado_at > now() - make_interval(secs => %s) LIMIT 1"
)
#: A pergunta «de que pedido e?», se foi a ultima coisa que se disse nesta conversa.
SQL_PERGUNTA: Final = (
    "SELECT botoes, criado_at > now() - make_interval(secs => %s) FROM ("
    "SELECT botoes, criado_at, texto FROM platform.agent_replies "
    "WHERE tenant_id = %s AND conversation_id = %s ORDER BY criado_at DESC LIMIT 1) r "
    "WHERE r.texto = %s AND r.criado_at > now() - make_interval(secs => %s)"
)
#: Se a ultima coisa que se disse nesta conversa foi isto, ha segundos.
SQL_ACABOU_DE_DIZER: Final = (
    "SELECT 1 FROM (SELECT texto, criado_at FROM platform.agent_replies "
    "WHERE tenant_id = %s AND conversation_id = %s ORDER BY criado_at DESC LIMIT 1) r "
    "WHERE r.texto = %s AND r.criado_at > now() - make_interval(secs => %s)"
)
SQL_ANEXAR: Final = "SELECT platform.manual_anexar(%s, %s, %s)"

#: «K7Q2M9X0», «pedido K7Q2M9X0», «é do K7Q2M9X0»: a resposta escrita a pergunta.
_SO_O_PEDIDO: Final = re.compile(
    rf"\s*(?:e )?(?:(?:d?[oa] )?pedido |d?[oa] )?({pm.NUMERO_PUBLICO.pattern})[\s.!]*", re.IGNORECASE
)
_UUID: Final = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_TOQUE_PAGUEI: Final = re.compile(f"{PREFIXO_DE_PAGUEI}({_UUID})")
_TOQUE_ANEXO: Final = re.compile(f"{PREFIXO_DO_ANEXO}({_UUID})(?::({_UUID}))?")
_COMPROVATIVO: Final = re.compile(r"\b(?:comprovativo|comprovante|talao)\b")
#: O que nega, o que ainda se vai fazer, e quem pede um a loja.
_NAO_E_ESTE: Final = re.compile(
    r"\b(?:nao|sem|quando|amanha|depois|logo|mais tarde|ja envio|ja mando|vou|vamos|quero|queria|preciso)\b"
)
#: O «É um comprovativo» do botao, escrito.
_E_UM_COMPROVATIVO: Final = re.compile(
    r"(?:sim|isso)?[\s,.]*(?:isto )?e (?:um |o |o meu |um dos )?(?:comprovativo|comprovante|talao)"
    r"(?: d[aoe] \w+)?[\s.!]*"
)


@dataclass(frozen=True, slots=True)
class Tratado:
    """O que ja esta respondido, e o que o grafo precisa de saber do resto."""

    wamids: frozenset[str] = frozenset()
    #: O id do botao «É um comprovativo» para a imagem que segue para o grafo.
    anexo: str | None = None
    #: O pedido que o cliente declarou pago aqui: a venda passa a «em verificação» (KAM-416).
    declarado: str | None = None

    def fim(self, invocacao: Any) -> dict[str, Any]:
        """O que o grafo deixava no estado depois de um «paguei» com o pedido dito (`passo_do_turno`)."""
        from .arestas import PAGAMENTO_DECLARADO

        return {
            "vertical": invocacao.vertical,
            "persona": invocacao.persona,
            "input_kind": "interactive",
            "avisos": (PAGAMENTO_DECLARADO,),
            "botao": f"{PREFIXO_DE_PAGO}{self.declarado}",
        }


@dataclass(frozen=True, slots=True)
class _Cobranca:
    charge_id: str
    numero: str
    estado: str
    aberta: bool
    no_passo: bool
    a_nascer: bool = False
    #: Fechou por prazo ao lado de uma por pagar: so serve para perguntar (KAM-584).
    fechada: bool = False


def interessa(invocacoes: Sequence[Any], textos: Mapping[str, str]) -> bool:
    """Se ha no lote alguma coisa para esta porta. Sem isto, todos os turnos iam a base."""
    return any(
        i.type in TIPOS
        or (i.botao or "").startswith((PREFIXO_DE_PAGUEI, PREFIXO_DO_ANEXO))
        or _e_um_comprovativo(textos.get(i.message_id or "", ""))
        or _so_o_pedido(textos.get(i.message_id or "", "")) is not None
        for i in invocacoes
    )


def _limpo(texto: str) -> str:
    return " ".join(sem_acento(texto.lower()).split())


def _e_um_comprovativo(texto: str) -> bool:
    return len(texto) <= 60 and _E_UM_COMPROVATIVO.fullmatch(_limpo(texto)) is not None


def _so_o_pedido(texto: str) -> str | None:
    lido = _SO_O_PEDIDO.fullmatch(sem_acento(texto)) if len(texto) <= 40 else None
    # Todos os numeros levam um algarismo ou nao se distinguem de uma palavra.
    return lido[1].upper() if lido and re.search(r"\d", lido[1]) else None


def _fala_do_pagamento(texto: str) -> bool:
    """«Segue o comprovativo», «já paguei, pode ver?»: a legenda diz o que a imagem e."""
    from .pagamento import declarou_pagamento

    limpo = _limpo(texto)
    return declarou_pagamento(texto) or bool(
        _COMPROVATIVO.search(limpo) and "?" not in limpo and not _NAO_E_ESTE.search(limpo)
    )


class _Lote:
    """O tratamento de um lote, dentro da transaccao de quem o cria."""

    def __init__(
        self,
        cursor: Any,
        invocacoes: Sequence[Any],
        textos: Mapping[str, str],
        agora: datetime.datetime,
        inicio: datetime.datetime,
        incompletos: bool,
        suprimido: Callable[[str], None],
        aviso: Callable[[str], None],
        com_prazo: bool = False,
    ) -> None:
        self.com_prazo = com_prazo
        self.cursor, self.invocacoes, self.textos = cursor, invocacoes, textos
        self.agora, self.inicio, self.incompletos = agora, inicio, incompletos
        self.suprimido, self.aviso = suprimido, aviso
        primeira = invocacoes[0]
        self.tenant_id = str(primeira.tenant_id)
        self.contact_id = str(primeira.contact_id).lower()
        self.conversation_id = str(primeira.conversation_id).lower()
        self.wamids: set[str] = set()
        self.anexo: str | None = None
        self.declarado: str | None = None

    def correr(self) -> Tratado:
        self.cursor.execute(SQL_CONTACTO_BLOQUEADO, (self.tenant_id, self.contact_id))
        contacto = self.cursor.fetchone()
        if contacto is None or contacto[0]:
            return Tratado()
        # O texto que declara o pagamento segue para o grafo, e e ele que responde.
        declara_ao_lado = " ".join(
            self.textos.get(i.message_id, "") for i in self.invocacoes
            if i.type not in TIPOS and i.message_id and self._declara(i)
        )
        # Primeiro o que diz o que o ficheiro e: «é o comprovativo» depois da imagem vale para ela.
        for invocacao in sorted(self.invocacoes, key=self._muda):
            if self._uma(invocacao, declara_ao_lado):
                self.wamids.add(invocacao.wamid)
        return Tratado(frozenset(self.wamids), self.anexo, self.declarado)

    def _muda(self, invocacao: Any) -> bool:
        return invocacao.type in TIPOS and not _fala_do_pagamento(self.textos.get(invocacao.message_id or "", ""))

    def _declara(self, invocacao: Any) -> bool:
        from .pagamento import declarou_pagamento

        return declarou_pagamento(self.textos.get(invocacao.message_id, ""))

    def _uma(self, invocacao: Any, declara_ao_lado: str) -> bool:
        """`True` se a mensagem ficou respondida (ou nao precisa de resposta)."""
        texto = self.textos.get(invocacao.message_id or "", "")
        pago = _TOQUE_PAGUEI.fullmatch(invocacao.botao or "")
        anexo = _TOQUE_ANEXO.fullmatch(invocacao.botao or "")
        escrito = invocacao.type not in TIPOS and _e_um_comprovativo(texto)
        if invocacao.type not in TIPOS and (numero := _so_o_pedido(texto)) is not None:
            anexo = _TOQUE_ANEXO.fullmatch(self._botao_do_pedido(numero))
        if not (pago or anexo or escrito or invocacao.type in TIPOS):
            return False
        self.cursor.execute(SQL_JA_RESPONDIDA, (self.tenant_id, self._chave(invocacao)))
        if self.cursor.fetchone() is not None:
            return True
        if pago:
            return self._pagou(invocacao, pago[1])
        if anexo:
            return self._e_o_comprovativo(invocacao, anexo[1], anexo[2])
        if escrito:
            self.cursor.execute(
                SQL_ULTIMO_POR_JUNTAR,
                (self.tenant_id, self.contact_id, self.conversation_id, PASSO_DO_PAGAMENTO.total_seconds()),
            )
            ultimo = self.cursor.fetchone()
            return ultimo is not None and self._e_o_comprovativo(invocacao, str(ultimo[0]), None)
        return self._ficheiro(invocacao, texto, declara_ao_lado)

    # ------------------------------------------------------------ os toques

    def _pagou(self, invocacao: Any, charge_id: str) -> bool:
        self.cursor.execute(
            SQL_COBRANCA_TOCADA, (self.tenant_id, charge_id, self.contact_id, pm.PROVIDER_MANUAL)
        )
        linha = self.cursor.fetchone()
        if linha is None:
            return self._responder(invocacao, "sem_cobranca", botoes=(BOTAO_HUMANO,))
        numero, estado, metodo = str(linha[0]), linha[1], linha[2]
        if estado in ("paga", PAGA_POR_OUTRA):
            return self._ja_paga(invocacao, numero, estado)
        desfecho = self._declarar(invocacao, charge_id, numero)
        if desfecho is None:
            pede = metodo != pm.METODO_EM_NUMERARIO and not self._tem_comprovativo(charge_id)
            return self._responder(invocacao, "declarado_com_pedido" if pede else "declarado")
        return self._responder(invocacao, desfecho, numero, botoes=(BOTAO_HUMANO,))

    def _declarar(self, invocacao: Any, charge_id: str, numero: str) -> str | None:
        """Declara esta cobranca e nenhuma outra. Devolve o texto do que correu mal, ou `None`."""
        try:
            pm.declarar_no_cursor(
                self.cursor, self.tenant_id, self.contact_id, invocacao.wamid, None, self.agora,
                escolher_por_declarar=True, incompletos=self.incompletos, suprimido=self.suprimido,
                cobranca=charge_id,
            )
        except pm.PagamentoManualRecusadoError as recusa:
            # Levanta antes de escrever: a transaccao continua a servir.
            return "sem_dono" if recusa.codigo == pm.SEM_DONO else "fechada"
        self.declarado = numero
        return None

    def _e_o_comprovativo(self, invocacao: Any, asset_id: str, charge_id: str | None) -> bool:
        possiveis = [c for c in self._cobrancas() if c.aberta or c.a_nascer]
        if charge_id is not None:
            alvo = next((c for c in possiveis if c.charge_id == charge_id), None)
            if alvo is None:
                return self._ja_nao_espera(invocacao, charge_id)
        elif not possiveis:
            return self._responder(invocacao, "sem_cobranca", botoes=(BOTAO_HUMANO,))
        elif fechadas := self._fechadas_ao_lado(possiveis):
            return self._perguntar_de_qual(invocacao, asset_id, [*fechadas, *possiveis])
        elif len(possiveis) > 1:
            return self._perguntar_de_qual(invocacao, asset_id, possiveis)
        else:
            alvo = possiveis[0]
        if alvo.a_nascer:
            # Ainda nao se declara nem se junta. A um toque responde-se sempre, tambem segundos
            # depois da mesma pergunta.
            return self._perguntar_de_qual(invocacao, asset_id, possiveis, de_novo=True)
        segundos = ALBUM.total_seconds()
        self.cursor.execute(SQL_DO_ALBUM, (self.tenant_id, asset_id, self.contact_id, segundos, segundos))
        ficheiros = [(str(a), estado) for a, estado in self.cursor.fetchall()]
        if not ficheiros:
            return self._responder(invocacao, "outro_ficheiro")
        desfechos = [self._juntar(alvo, a, estado, declara=alvo.estado == "emitida") for a, estado in ficheiros]
        return self._dizer(invocacao, alvo, desfechos[0], declara=alvo.estado == "emitida")

    def _ja_nao_espera(self, invocacao: Any, charge_id: str) -> bool:
        self.cursor.execute(
            SQL_COBRANCA_TOCADA, (self.tenant_id, charge_id, self.contact_id, pm.PROVIDER_MANUAL)
        )
        linha = self.cursor.fetchone()
        if linha is None:
            return self._responder(invocacao, "sem_cobranca", botoes=(BOTAO_HUMANO,))
        if linha[1] in ("paga", PAGA_POR_OUTRA):
            return self._ja_paga(invocacao, str(linha[0]), linha[1])
        return self._responder(invocacao, "fechada", str(linha[0]), botoes=(BOTAO_HUMANO,))

    def _ja_paga(self, invocacao: Any, numero: str, estado: str) -> bool:
        """Quem pagou pelas duas cobrancas tem um colega a um toque."""
        return self._responder(invocacao, "paga", numero, botoes=(BOTAO_HUMANO,) if estado == PAGA_POR_OUTRA else ())

    # ----------------------------------------------------------- o ficheiro

    def _ficheiro(self, invocacao: Any, legenda: str, declara_ao_lado: str) -> bool:
        cobrancas = self._cobrancas()
        abertas = [c for c in cobrancas if c.aberta]
        possiveis = [c for c in cobrancas if c.aberta or c.a_nascer]
        if not possiveis:
            # Pagou, a loja respondeu, e o ficheiro chegou depois: diz-se em que ficou.
            recente = next((c for c in cobrancas if c.no_passo), None)
            return not legenda and recente is not None and self._ja_fechou(invocacao, recente)
        self.cursor.execute(SQL_FICHEIRO, (self.tenant_id, invocacao.wamid, self.contact_id))
        linha = self.cursor.fetchone()
        guardado = linha is not None and linha[1] in ("pendente", "armazenado")
        fala = bool(legenda) and _fala_do_pagamento(legenda)
        if declara_ao_lado:
            # Qual delas o texto declara decide-o o grafo: so se escolhe aqui o que ele nomeia.
            alvos = possiveis
        else:
            alvos = [c for c in abertas if c.no_passo] or (possiveis if fala else [])
        dito = legenda if fala else declara_ao_lado
        ditos = [c for c in possiveis if c.numero in pm.numeros_no_texto(dito)]
        alvos = ditos or alvos
        if not alvos or (legenda and not fala):
            return self._fora_do_passo(invocacao, linha, guardado, legenda, possiveis)
        if not guardado:
            return self._responder(invocacao, "outro_ficheiro")
        asset_id, estado = str(linha[0]), linha[1]
        if not ditos and alvos is possiveis:
            alvos = [*self._fechadas_ao_lado(possiveis), *possiveis]
        if len(alvos) > 1 or alvos[0].a_nascer:
            return self._perguntar_de_qual(invocacao, asset_id, alvos)
        alvo = alvos[0]
        do_album = self._do_mesmo_album(alvo.charge_id)
        # O texto ao lado declara no grafo.
        declara = alvo.estado == "emitida" and not declara_ao_lado
        desfecho = self._juntar(alvo, asset_id, estado, declara=declara)
        if declara_ao_lado:
            return True
        if (do_album and desfecho != "cheio") or desfecho == "repetido":
            if declara:
                self._declarar(invocacao, alvo.charge_id, alvo.numero)
            return True
        return self._dizer(invocacao, alvo, desfecho, declara=declara)

    def _ja_fechou(self, invocacao: Any, recente: _Cobranca) -> bool:
        """Em que ficou o pedido, com saida para quem mandou outra coisa, e uma vez por album (KAM-523).

        shortcut: noutro turno, a fotografia a seguir a uma com legenda tem esta resposta alem da dela, e
        uma que se calou, entregue outra vez sozinha depois do intervalo, tambem. Revê-se se a volta no
        telefone o mostrar.
        """
        outras = [i for i in self.invocacoes if i is not invocacao and i.wamid not in self.wamids]
        if any(self.textos.get(i.message_id or "") for i in outras):
            # A legenda ou o texto que vieram com ela respondem pelo lote, no grafo.
            return False
        for irma in self.invocacoes:
            if irma is not invocacao and irma.type in TIPOS:
                self.cursor.execute(SQL_JA_RESPONDIDA, (self.tenant_id, self._chave(irma)))
                if self.cursor.fetchone() is not None:
                    return True
        paga = recente.estado == "paga"
        texto = "ficheiro_ja_paga" if paga else "fechada"
        self.cursor.execute(
            SQL_ACABOU_DE_DIZER,
            (
                self.tenant_id, self.conversation_id, TEXTOS[texto].format(numero=recente.numero),
                ALBUM.total_seconds(),
            ),
        )
        if self.cursor.fetchone() is not None:
            return True
        botoes = (BOTAO_PROCURAR, BOTAO_HUMANO) if paga else (BOTAO_HUMANO, BOTAO_PROCURAR)
        return self._responder(invocacao, texto, recente.numero, botoes=botoes)

    def _fora_do_passo(
        self, invocacao: Any, linha: Any, guardado: bool, legenda: str, possiveis: list[_Cobranca]
    ) -> bool:
        """A imagem segue para o grafo com o botao dela; um PDF, que o grafo nao conhece, pergunta-se aqui."""
        if not guardado:
            return False
        asset_id = str(linha[0])
        botao = f"{PREFIXO_DO_ANEXO}{asset_id}"
        if len(possiveis) == 1 and not self._fechadas_ao_lado(possiveis):
            botao = f"{botao}:{possiveis[0].charge_id}"
        if invocacao.type == "document" and not legenda:
            return self._responder(invocacao, "o_que_e", botoes=(botao, BOTAO_HUMANO))
        self.anexo = botao
        return False

    def _perguntar_de_qual(
        self, invocacao: Any, asset_id: str, alvos: list[_Cobranca], *, de_novo: bool = False
    ) -> bool:
        # shortcut: tres botoes, os pedidos mais recentes; quem tem quatro por pagar nao ve o quarto, e
        # manda o ficheiro com o numero na legenda. Revê-se se aparecer um cliente com mais.
        fechadas = [c for c in alvos if c.fechada]
        alvos = [c for c in alvos if not c.fechada]
        pergunta = self._pergunta()
        if pergunta is not None and pergunta[1] and not de_novo:
            # O resto do album: o toque junta-os todos (`SQL_DO_ALBUM`).
            return True
        return self._responder(
            invocacao,
            "de_que_pedido",
            botoes=tuple(
                {"id": f"{PREFIXO_DO_ANEXO}{asset_id}:{c.charge_id}", "titulo": f"Pedido {c.numero}"}
                # Primeiro os que ja se podem escolher (KAM-535).
                for c in [*fechadas[: max(1, 3 - len(alvos))], *sorted(alvos, key=lambda c: c.a_nascer)][:3]
            ),
        )

    # ------------------------------------------------------------ as escritas

    def _juntar(self, alvo: _Cobranca, asset_id: str, estado: str, *, declara: bool) -> str:
        """Junta o ficheiro. `declara`: o aviso da declaracao, que vem a seguir, ja fala dele."""
        primeiro = not self._tem_comprovativo(alvo.charge_id)
        self.cursor.execute(SQL_ANEXAR, (alvo.charge_id, self.contact_id, asset_id))
        desfecho = str(self.cursor.fetchone()[0])
        if desfecho != "associado":
            return desfecho
        if primeiro and not declara and alvo.estado == "pendente_confirmacao":
            self._avisar_o_dono(alvo)
        if estado != "armazenado":
            self.aviso("associacao_adiada")
            return "adiado"
        return desfecho

    def _avisar_o_dono(self, alvo: _Cobranca) -> None:
        if confirmacoes_paradas.paradas(self.cursor):
            self.suprimido("confirmacoes_paradas")
            return
        aviso = AVISO_AO_DONO if pagamento_no_painel.ligado() else AVISO_AO_DONO_SEM_PAINEL
        orcamento.avisar_o_dono(
            self.cursor,
            self.tenant_id,
            aviso.format(numero=alvo.numero),
            f"pagamento:{alvo.charge_id}:comprovativo:aviso_ao_dono",
            self.agora,
            self.suprimido,
        )

    def _dizer(self, invocacao: Any, alvo: _Cobranca, desfecho: str, *, declara: bool) -> bool:
        if desfecho == "fechada":
            return self._ja_nao_espera(invocacao, alvo.charge_id)
        if desfecho == "desconhecido":
            return self._responder(invocacao, "outro_ficheiro")
        if declara:
            falhou = self._declarar(invocacao, alvo.charge_id, alvo.numero)
            if falhou is not None:
                return self._responder(invocacao, falhou, alvo.numero, botoes=(BOTAO_HUMANO,))
        chave = desfecho if desfecho in ("cheio", "adiado") else "recebido"
        return self._responder(invocacao, chave, alvo.numero)

    def _responder(
        self, invocacao: Any, texto: str, numero: str = "", botoes: Sequence[str | Mapping[str, Any]] = ()
    ) -> bool:
        gravar_resposta(
            self.cursor,
            {
                "tenant_id": self.tenant_id,
                "contact_id": self.contact_id,
                "conversation_id": self.conversation_id,
                "thread_id": f"{self.tenant_id}:{self.contact_id}",
            },
            TEXTOS[texto].format(numero=numero),
            chave=self._chave(invocacao),
            botoes=botoes,
            turno_iniciado_em=self.inicio,
        )
        return True

    # ------------------------------------------------------------ as leituras

    def _pergunta(self) -> Any:
        """`(botoes, ha segundos)` da pergunta «de que pedido e?» ainda por responder, ou `None`."""
        self.cursor.execute(
            SQL_PERGUNTA,
            (
                ALBUM.total_seconds(), self.tenant_id, self.conversation_id, TEXTOS["de_que_pedido"],
                PASSO_DO_PAGAMENTO.total_seconds(),
            ),
        )
        return self.cursor.fetchone()

    def _botao_do_pedido(self, numero: str) -> str:
        """O botao da pergunta com este numero: escreve-lo vale o toque. Sem pergunta, vazio."""
        pergunta = self._pergunta()
        titulo = f"Pedido {numero}"
        return next((str(b["id"]) for b in (pergunta[0] if pergunta else ()) if b.get("titulo") == titulo), "")

    @staticmethod
    def _chave(invocacao: Any) -> str:
        return f"comprovativo_do_cliente:{invocacao.wamid}"

    def _cobrancas(self) -> list[_Cobranca]:
        self.cursor.execute(
            SQL_COBRANCAS,
            (
                PASSO_DO_PAGAMENTO.total_seconds(), self.tenant_id, self.contact_id,
                pm.PROVIDER_MANUAL, pm.METODO_EM_NUMERARIO,
            ),
        )
        return [
            _Cobranca(str(c).lower(), str(n), e, bool(aberta), bool(no_passo), bool(a_nascer))
            for c, n, e, _criado, aberta, no_passo, a_nascer in self.cursor.fetchall()
        ]

    def _fechadas_ao_lado(self, possiveis: list[_Cobranca]) -> list[_Cobranca]:
        """Sem a `KAMBA_NUMERARIO` o aviso do prazo nao manda escrever «ja paguei», e nada muda."""
        if not self.com_prazo:
            return []
        self.cursor.execute(
            SQL_FECHADAS_AO_LADO,
            (
                self.tenant_id, self.contact_id, pm.PROVIDER_MANUAL, pm.METODO_EM_NUMERARIO,
                self.agora - pm.DIAS_FORA_DO_PRAZO, [c.charge_id for c in possiveis],
            ),
        )
        return [
            _Cobranca(str(c).lower(), str(n), "expirada", False, False, fechada=True)
            for c, n, _ate in self.cursor.fetchall()
        ]

    def _tem_comprovativo(self, charge_id: str) -> bool:
        self.cursor.execute(pm.SQL_HA_COMPROVATIVO, (self.tenant_id, charge_id))
        return self.cursor.fetchone() is not None

    def _do_mesmo_album(self, charge_id: str) -> bool:
        self.cursor.execute(SQL_DO_MESMO_ALBUM, (self.tenant_id, charge_id, ALBUM.total_seconds()))
        return self.cursor.fetchone() is not None


def tratar(
    ligacao: Any,
    invocacoes: Sequence[Any],
    textos: Mapping[str, str],
    agora: datetime.datetime,
    *,
    inicio_do_turno: datetime.datetime | None = None,
    incompletos: bool = False,
    suprimido: Callable[[str], None] | None = None,
    aviso: Callable[[str], None] | None = None,
    com_prazo: bool = False,
) -> Tratado:
    """O lote de um cliente, numa transaccao. `textos` por `message_id`, crus: nao vao a registo nenhum."""
    calado: Callable[[str], None] = lambda _motivo: None
    with tenant_guard.tx(ligacao, str(invocacoes[0].tenant_id)) as cursor:
        return _Lote(
            cursor, invocacoes, textos, agora, inicio_do_turno or agora, incompletos,
            suprimido or calado, aviso or calado, com_prazo,
        ).correr()


class PortaDoComprovativo:
    """A porta `comprovativos` do `ExecutorDeTurnos`: uma ligacao `kamba_app` por lote que lhe interesse."""

    __slots__ = ("_abrir", "_relogio", "_incompletos", "_com_prazo", "_aviso", "_aviso_ao_dono")

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        *,
        aviso: Callable[[str], None],
        aviso_ao_dono: Callable[[str], None],
        incompletos: bool = False,
        com_prazo: bool = False,
        relogio: Callable[[], datetime.datetime] | None = None,
    ) -> None:
        self._abrir = abrir_ligacao
        self._aviso = aviso
        self._aviso_ao_dono = aviso_ao_dono
        self._incompletos = incompletos
        self._com_prazo = com_prazo
        self._relogio = relogio or (lambda: datetime.datetime.now(datetime.UTC))

    def _tratar(
        self, invocacoes: Sequence[Any], textos: Mapping[str, str], inicio: datetime.datetime | None
    ) -> Tratado:
        ligacao = self._abrir()
        try:
            return tratar(
                ligacao, invocacoes, textos, self._relogio(), inicio_do_turno=inicio,
                incompletos=self._incompletos, suprimido=self._aviso_ao_dono, aviso=self._aviso,
                com_prazo=self._com_prazo,
            )
        finally:
            ligacao.close()

    async def tratar(self, invocacoes: Sequence[Any], textos: Mapping[str, str]) -> Tratado:
        """Uma falha **levanta** e o turno repete-se: o ficheiro esta guardado, e a associacao tenta-se."""
        primeira = invocacoes[0]
        if (
            primeira.persona != PERSONA_CLIENTE
            or primeira.vertical != VERTICAL
            or not interessa(invocacoes, textos)
        ):
            return Tratado()
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._tratar, invocacoes, textos, INICIO_DO_TURNO.get()), PRAZO_S
            )
        except Exception:
            self._aviso("tentativa")
            raise
